### Concurrency Architecture

The server uses a thread-per-connection model. The listening thread accepts each
TCP connection and starts a daemon worker thread. That worker reads newline-
delimited messages, registers the player after `CONNECT`, and routes later
messages to the player's game. A game can therefore be accessed by either
player's worker thread.

### Connection Lifecycle

1. **Accept:** The server binds to `0.0.0.0`, listens on the requested port, and
   accepts client sockets.
2. **Register:** Each accepted socket gets a `ClientConnection` and worker
   thread. The first player waits in the lobby; the second distinct player
   starts the game.
3. **Play:** Workers receive and validate messages. `Game.handle` serializes
   move processing and broadcasts updates to the two player connections.
4. **Unexpected disconnect:** EOF or a socket error closes that socket and
   marks its player `TEMPORARILY_DISCONNECTED`. The game retains its board,
   score, active turn, and player slot for 60 seconds. A new `CONNECT` with the
   same alias replaces the socket and sends `STATE_RESUME` to both player
   slots. If the grace period expires, the opponent wins by forfeit.
5. **Cleanup:** An intentional `DISCONNECT`, a completed game, or an expired
   grace period ends the match, closes its sockets, and releases the active
   game room. The listening thread remains available for another match.

### Shared State and Synchronization

* **Game board:** A 6-row by 7-column grid stored in the `GameState`.
* **Active turn and scores:** Stored with the active `Game`. Scores are match
  points: 0-0 while a game is in progress, 1-0 (or 0-1) for a win or forfeit,
  and 0.5-0.5 for a draw. They are not cumulative across multiple games.
* **Player connections and disconnect status:** Stored in each `Game`; the
  lobby's waiting player and the active game are stored in `GameServer`.

The server lock protects lobby and active-game registration. Each `Game` uses
an `RLock` to serialize state changes, reconnection, and game completion.
Each `ClientConnection` has a send lock to prevent concurrent writes from
interleaving bytes on its socket. These locks protect different resources;
there is no single global lock around all server operations.

### State and Score Broadcast Sequence

```mermaid
sequenceDiagram
    participant Server
    actor Client1
    actor Client2

    Client1->>Server: CONNECT Payload
    Server->>Client1: LOBBY_WAIT
    Client2->>Server: CONNECT Payload
    Server->>Client1: GAME_START (roles, active turn, scores)
    Server->>Client2: GAME_START (roles, active turn, scores)

    loop Each turn until a terminal result
        alt Player 1 turn
            Client1->>Server: MOVE
        else Player 2 turn
            Client2->>Server: MOVE
        end
        alt Valid nonterminal move
            Server->>Server: Validate and update board under Game lock
            Server->>Client1: STATE_UPDATE (board, scores, active turn)
            Server->>Client2: STATE_UPDATE (board, scores, active turn)
        else Invalid or out-of-turn move
            Server->>Server: Send ERROR only to requesting player
        else Connect Four or full-board draw
            Server->>Client1: GAME_OVER (result, board, scores)
            Server->>Client2: GAME_OVER (result, board, scores)
        end

        opt Unexpected disconnect
            Client1--xServer: EOF or socket error
            Note over Server: Preserve game state for 60 seconds
            alt Reconnect before timeout
                Client1->>Server: CONNECT (same alias)
                Server->>Client1: STATE_RESUME (board, scores, turn, roles)
                Server->>Client2: STATE_RESUME (board, scores, turn, roles)
            else Grace period expires
                Server->>Client1: GAME_OVER (FORFEIT)
                Server->>Client2: GAME_OVER (FORFEIT)
            end
        end

        opt Intentional DISCONNECT
            Client1->>Server: DISCONNECT
            Server->>Client1: GAME_OVER (result, board, scores)
            Server->>Client2: GAME_OVER (result, board, scores)
        end
    end
    Note over Server: GAME_OVER ends the match, cleanup closes game sockets
    Server->>Server: Close game sockets and release active room