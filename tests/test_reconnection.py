"""Socket-level tests for active-game reconnection."""

from __future__ import annotations

import socket
import sys
import time
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from protocol_handler import extract_messages
from server import ClientConnection, GameServer


class ReconnectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = GameServer(0)
        self.sockets: list[socket.socket] = []
        self.player_1, self.player_1_peer = self._connection("Alice")
        self.player_2, self.player_2_peer = self._connection("Bob")
        self.server.register(self.player_1, "Alice")
        self.assertEqual(self._receive(self.player_1_peer)["msg_type"], "LOBBY_WAIT")
        self.server.register(self.player_2, "Bob")
        self.game = self.server.active_game
        self.assertIsNotNone(self.game)
        self.assertEqual(self._receive(self.player_1_peer)["msg_type"], "GAME_START")
        self.assertEqual(self._receive(self.player_2_peer)["msg_type"], "GAME_START")

    def tearDown(self) -> None:
        if self.game is not None and not self.game.finished:
            for timer in self.game.disconnect_timers.values():
                timer.cancel()
            self.game.finished = True
        for sock in self.sockets:
            sock.close()

    def _connection(
        self, player_id: str
    ) -> tuple[ClientConnection, socket.socket]:
        server_socket, peer_socket = socket.socketpair()
        self.sockets.extend((server_socket, peer_socket))
        client = ClientConnection(server_socket, ("local", 0))
        client.player_id = player_id
        return client, peer_socket

    @staticmethod
    def _receive(sock: socket.socket) -> dict[str, Any]:
        data = b""
        while b"\n" not in data:
            data += sock.recv(4096)
        messages, remainder = extract_messages(data)
        if remainder or len(messages) != 1:
            raise AssertionError("Expected exactly one complete protocol message")
        return messages[0]

    def test_reconnect_resumes_and_broadcasts_authoritative_state(self) -> None:
        assert self.game is not None
        self.game.handle(
            self.player_1,
            {
                "msg_type": "MOVE",
                "player_id": "Alice",
                "payload": {"column": 3},
                "timestamp": 1,
            },
        )
        self._receive(self.player_1_peer)
        self._receive(self.player_2_peer)
        self.game.disconnect(self.player_1, "connection_lost")

        replacement, replacement_peer = self._connection("Alice")
        self.server.register(replacement, "Alice")
        resumed_player = self._receive(replacement_peer)
        resumed_opponent = self._receive(self.player_2_peer)

        for message in (resumed_player, resumed_opponent):
            self.assertEqual(message["msg_type"], "STATE_RESUME")
            self.assertEqual(message["payload"]["board"][5][3], "X")
            self.assertEqual(message["payload"]["active_player"], "player_2")
            self.assertEqual(
                message["payload"]["scores"],
                {"player_1": 0, "player_2": 0},
            )
        self.assertIs(self.game.players["player_1"], replacement)

    def test_grace_period_expiry_ends_match_by_forfeit(self) -> None:
        assert self.game is not None
        self.game.disconnect(self.player_1, "connection_lost")
        self.game.disconnect_deadlines["player_1"] = time.monotonic() - 1
        self.game._expire_player("player_1")

        game_over = self._receive(self.player_2_peer)
        self.assertEqual(game_over["msg_type"], "GAME_OVER")
        self.assertEqual(game_over["payload"]["reason"], "reconnection_timeout")
        self.assertEqual(game_over["payload"]["winner"], "Bob")
        self.assertEqual(
            game_over["payload"]["scores"],
            {"player_1": 0, "player_2": 1},
        )
        self.assertIsNone(self.server.active_game)


if __name__ == "__main__":
    unittest.main()
