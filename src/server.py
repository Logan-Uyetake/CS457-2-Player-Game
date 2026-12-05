"""Threaded, terminal-friendly Connect Four TCP server."""

from __future__ import annotations

import argparse
import socket
import threading
import time
from typing import Any

from gamestate import COLUMNS, GameState
from protocol_handler import extract_messages, serialize_message


RECONNECTION_GRACE_SECONDS = 60


def _message(msg_type: str, **fields: Any) -> dict[str, Any]:
    """Build a protocol message with the current Unix timestamp."""
    return {"msg_type": msg_type, **fields, "timestamp": int(time.time())}


class ClientConnection:
    """Hold a connected client's socket and its assigned game details."""

    def __init__(self, sock: socket.socket, address: tuple[str, int]) -> None:
        """Initialize connection state for a newly accepted socket."""
        self.socket = sock
        self.address = address
        self.player_id = ""
        self.role = ""
        self.send_lock = threading.Lock()
        self.game: Game | None = None
        self.closed = False

    def send(self, message: dict[str, Any]) -> None:
        """Serialize and send one message without interleaving socket writes."""
        packet = serialize_message(message)
        with self.send_lock:
            self.socket.sendall(packet)

    def close(self) -> None:
        """Close the socket, tolerating an already-disconnected peer."""
        if self.closed:
            return
        self.closed = True
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


class Game:
    """Manage a match and serialize access to its shared game state."""

    def __init__(
        self,
        server: "GameServer",
        player_1: ClientConnection,
        player_2: ClientConnection,
    ) -> None:
        """Assign player roles and initialize a new match."""
        self.server = server
        self.players = {"player_1": player_1, "player_2": player_2}
        self.state = GameState()
        self.scores: dict[str, int | float] = {"player_1": 0, "player_2": 0}
        # Match methods can call one another while holding this lock.
        self.lock = threading.RLock()
        self.finished = False
        self.player_status = {"player_1": "CONNECTED", "player_2": "CONNECTED"}
        self.disconnect_deadlines: dict[str, float] = {}
        self.disconnect_timers: dict[str, threading.Timer] = {}
        player_1.role = "player_1"
        player_2.role = "player_2"
        player_1.game = self
        player_2.game = self

    def start(self) -> None:
        """Notify both players that the game has started."""
        for player, piece in (
            (self.players["player_1"], "X"),
            (self.players["player_2"], "O"),
        ):
            try:
                player.send(
                    _message(
                        "GAME_START",
                        payload={
                            "player_1": {
                                "player_id": self.players["player_1"].player_id,
                                "piece": "X",
                            },
                            "player_2": {
                                "player_id": self.players["player_2"].player_id,
                                "piece": "O",
                            },
                            "active_player": "player_1",
                            "scores": self.scores.copy(),
                        },
                        server_message=f"Game started. You are {piece}.",
                    )
                )
            except OSError:
                self.disconnect(player, "connection_lost")

    def handle(self, client: ClientConnection, message: dict[str, Any]) -> None:
        """Validate and process a client's move or intentional departure."""
        if message["msg_type"] == "DISCONNECT":
            self.disconnect(client, "forfeit")
            return
        if message["msg_type"] != "MOVE":
            client.send(
                _message(
                    "ERROR",
                    payload={
                        "type_of_error": "unexpected_message",
                        "error_message": (
                            "Only MOVE or DISCONNECT is accepted during a game."
                        ),
                    },
                )
            )
            return

        with self.lock:
            if self.finished:
                return
            if message["player_id"] != client.player_id:
                self._send_error(
                    client,
                    "player_id_mismatch",
                    "The player_id does not match your connection.",
                )
                return
            if client.role != self.state.active_player:
                self._send_error(client, "out_of_turn", "It is not your turn.")
                return

            column = message["payload"]["column"]
            if not 0 <= column < COLUMNS:
                self._send_error(
                    client,
                    "invalid_coordinates",
                    f"Choose a column from 0 to {COLUMNS - 1}.",
                )
                return
            piece = "X" if client.role == "player_1" else "O"
            row = self.state.drop_piece(column, piece)
            if row is None:
                self._send_error(
                    client,
                    "invalid_coordinates",
                    "That column is full; choose another.",
                )
                return

            if self.state.has_won(row, column, piece):
                self._finish(
                    winner=client.player_id,
                    result="WIN",
                    reason="connect_four",
                )
            elif self.state.is_draw():
                self._finish(winner="", result="DRAW", reason="board_full")
            else:
                self.state.active_player = (
                    "player_2" if client.role == "player_1" else "player_1"
                )
                self._broadcast(
                    _message(
                        "STATE_UPDATE",
                        payload={
                            "board": self.state.board,
                            "active_player": self.state.active_player,
                            "scores": self.scores.copy(),
                        },
                    )
                )

    def reconnect(self, client: ClientConnection, player_id: str) -> str:
        """Attach a returning player before their reconnection grace period ends."""
        with self.lock:
            if self.finished:
                return "finished"
            role = next(
                (
                    player_role
                    for player_role, player in self.players.items()
                    if player.player_id == player_id
                ),
                None,
            )
            if role is None:
                return "unknown_player"
            if self.player_status[role] == "CONNECTED":
                return "already_connected"
            if time.monotonic() >= self.disconnect_deadlines[role]:
                self._expire_player(role)
                return "grace_period_expired"

            old_client = self.players[role]
            timer = self.disconnect_timers.pop(role, None)
            if timer is not None:
                timer.cancel()
            client.player_id = player_id
            client.role = role
            client.game = self
            self.players[role] = client
            self.player_status[role] = "CONNECTED"
            self.disconnect_deadlines.pop(role, None)
            old_client.close()

            self._broadcast(
                _message(
                    "STATE_RESUME",
                    payload={
                        "board": self.state.board,
                        "active_player": self.state.active_player,
                        "scores": self.scores.copy(),
                        "player_1": {
                            "player_id": self.players["player_1"].player_id,
                            "piece": "X",
                        },
                        "player_2": {
                            "player_id": self.players["player_2"].player_id,
                            "piece": "O",
                        },
                    },
                )
            )
            return "reconnected"

    def disconnect(self, client: ClientConnection, reason: str) -> None:
        """Forfeit deliberate departures and retain state after socket loss."""
        with self.lock:
            if self.finished or self.players.get(client.role) is not client:
                return
            if reason != "forfeit":
                self.player_status[client.role] = "TEMPORARILY_DISCONNECTED"
                if client.role in self.disconnect_timers:
                    return
                deadline = time.monotonic() + RECONNECTION_GRACE_SECONDS
                self.disconnect_deadlines[client.role] = deadline
                timer = threading.Timer(
                    RECONNECTION_GRACE_SECONDS,
                    self._expire_player,
                    args=(client.role,),
                )
                timer.daemon = True
                self.disconnect_timers[client.role] = timer
                timer.start()
                print(
                    f"{client.player_id} disconnected; holding the game for "
                    f"{RECONNECTION_GRACE_SECONDS} seconds.",
                    flush=True,
                )
                return
            opponent = self.players[
                "player_2" if client.role == "player_1" else "player_1"
            ]
            self._finish(
                winner=opponent.player_id,
                result="FORFEIT",
                reason="opponent_forfeit",
            )

    def _expire_player(self, role: str) -> None:
        """End the match if a disconnected player does not return in time."""
        with self.lock:
            if self.finished or self.player_status[role] != "TEMPORARILY_DISCONNECTED":
                return
            remaining = self.disconnect_deadlines[role] - time.monotonic()
            if remaining > 0:
                timer = threading.Timer(
                    remaining, self._expire_player, args=(role,)
                )
                timer.daemon = True
                self.disconnect_timers[role] = timer
                timer.start()
                return
            opponent_role = "player_2" if role == "player_1" else "player_1"
            opponent = self.players[opponent_role]
            self._finish(
                winner=opponent.player_id,
                result="FORFEIT",
                reason="reconnection_timeout",
            )

    def _send_error(
        self, client: ClientConnection, error_type: str, text: str
    ) -> None:
        """Send an error response to one player."""
        try:
            client.send(
                _message(
                    "ERROR",
                    payload={"type_of_error": error_type, "error_message": text},
                )
            )
        except OSError:
            self.disconnect(client, "connection_lost")

    def _broadcast(self, message: dict[str, Any]) -> None:
        """Send a message to both players and handle failed connections."""
        failed_players = []
        for player in self.players.values():
            try:
                player.send(message)
            except OSError:
                failed_players.append(player)
        for player in failed_players:
            self.disconnect(player, "connection_lost")

    def _finish(self, winner: str, result: str, reason: str) -> None:
        """Broadcast the final result and release the match's connections."""
        if self.finished:
            return
        self.finished = True
        if result == "DRAW":
            self.scores = {"player_1": 0.5, "player_2": 0.5}
        elif winner:
            winner_role = next(
                role
                for role, player in self.players.items()
                if player.player_id == winner
            )
            self.scores = {
                "player_1": int(winner_role == "player_1"),
                "player_2": int(winner_role == "player_2"),
            }
        for timer in self.disconnect_timers.values():
            timer.cancel()
        self.disconnect_timers.clear()
        self._broadcast(
            _message(
                "GAME_OVER",
                payload={
                    "result": result,
                    "winner": winner,
                    "reason": reason,
                    "board": self.state.board,
                    "scores": self.scores.copy(),
                },
            )
        )
        self.server.game_finished(self)
        for player in self.players.values():
            player.close()


class GameServer:
    """Accept client connections and pair them into one active game."""

    def __init__(self, port: int) -> None:
        """Initialize server state for the requested listening port."""
        self.port = port
        self.lock = threading.Lock()
        self.waiting_player: ClientConnection | None = None
        self.active_game: Game | None = None

    def game_finished(self, game: Game) -> None:
        """Clear the finished game so another pair of players can connect."""
        with self.lock:
            if self.active_game is game:
                self.active_game = None

    def register(self, client: ClientConnection, player_id: str) -> None:
        """Add a player to the waiting lobby or start a match."""
        game_to_start: Game | None = None
        with self.lock:
            active_game = self.active_game
            if active_game is None:
                if self.waiting_player is None:
                    client.player_id = player_id
                    self.waiting_player = client
                    client.send(
                        _message(
                            "LOBBY_WAIT",
                            server_message="Waiting for player 2 to connect...",
                        )
                    )
                    print(f"{player_id} joined; waiting for player 2.", flush=True)
                    return
                if self.waiting_player.player_id == player_id:
                    client.send(
                        _message(
                            "ERROR",
                            payload={
                                "type_of_error": "duplicate_player_id",
                                "error_message": (
                                    "Choose a player name different from Player 1."
                                ),
                            },
                        )
                    )
                    client.close()
                    return

                client.player_id = player_id
                first = self.waiting_player
                self.waiting_player = None
                game_to_start = Game(self, first, client)
                self.active_game = game_to_start
                print(
                    f"Starting game: {first.player_id} (X) vs {player_id} (O).",
                    flush=True,
                )
        if active_game is not None:
            reconnect_result = active_game.reconnect(client, player_id)
            if reconnect_result == "reconnected":
                print(f"{player_id} reconnected to the active game.", flush=True)
                return
            errors = {
                "already_connected": (
                    "duplicate_player_id",
                    "That player is already connected.",
                ),
                "grace_period_expired": (
                    "reconnection_expired",
                    "Your reconnection grace period has expired.",
                ),
                "unknown_player": (
                    "game_in_progress",
                    "A game is already in progress with different players.",
                ),
                "finished": (
                    "game_in_progress",
                    "A game is already in progress. Try again later.",
                ),
            }
            error_type, error_text = errors[reconnect_result]
            try:
                client.send(
                    _message(
                        "ERROR",
                        payload={
                            "type_of_error": error_type,
                            "error_message": error_text,
                        },
                    )
                )
            except OSError:
                pass
            client.close()
            return
        if game_to_start is not None:
            game_to_start.start()

    def remove_waiting(self, client: ClientConnection) -> None:
        """Remove a disconnected client if it is still waiting for an opponent."""
        with self.lock:
            if self.waiting_player is client:
                self.waiting_player = None

    def serve_forever(self) -> None:
        """Bind the listening socket and accept clients indefinitely."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listening_socket:
            listening_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listening_socket.bind(("0.0.0.0", self.port))
            listening_socket.listen()
            print(
                f"Connect Four server listening on 0.0.0.0:{self.port}",
                flush=True,
            )
            while True:
                client_socket, address = listening_socket.accept()
                client = ClientConnection(client_socket, address)
                worker = threading.Thread(
                    target=self._serve_client,
                    args=(client,),
                    name=f"client-{address[0]}-{address[1]}",
                    daemon=True,
                )
                worker.start()

    def _serve_client(self, client: ClientConnection) -> None:
        """Read framed messages and route them to lobby or match handling."""
        buffer = b""
        registered = False
        try:
            while True:
                chunk = client.socket.recv(4096)
                if not chunk:
                    break
                messages, buffer = extract_messages(buffer + chunk)
                for message in messages:
                    if not registered:
                        if message["msg_type"] != "CONNECT":
                            client.send(
                                _message(
                                    "ERROR",
                                    payload={
                                        "type_of_error": "expected_connect",
                                        "error_message": (
                                            "Send CONNECT before any other message."
                                        ),
                                    },
                                )
                            )
                            return
                        player_id = message["player_id"].strip()
                        if not player_id or len(player_id) > 24:
                            client.send(
                                _message(
                                    "ERROR",
                                    payload={
                                        "type_of_error": "invalid_player_id",
                                        "error_message": (
                                            "Player names must be 1 to 24 characters."
                                        ),
                                    },
                                )
                            )
                            return
                        self.register(client, player_id)
                        registered = True
                    elif client.game is not None:
                        client.game.handle(client, message)
                    else:
                        client.send(
                            _message(
                                "ERROR",
                                payload={
                                    "type_of_error": "not_in_game",
                                    "error_message": "You are not currently in a game.",
                                },
                            )
                        )
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        except ValueError as exc:
            try:
                client.send(
                    _message(
                        "ERROR",
                        payload={
                            "type_of_error": "malformed_message",
                            "error_message": str(exc),
                        },
                    )
                )
            except OSError:
                pass
        finally:
            if not registered:
                self.remove_waiting(client)
            elif client.game is None:
                self.remove_waiting(client)
            elif not client.game.finished:
                client.game.disconnect(client, "connection_lost")
            client.close()


def main() -> None:
    """Parse command-line options and start the server."""
    parser = argparse.ArgumentParser(
        description="Run the terminal Connect Four server."
    )
    parser.add_argument(
        "-p", "--port", type=int, required=True, help="TCP listening port"
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    GameServer(args.port).serve_forever()


if __name__ == "__main__":
    main()
