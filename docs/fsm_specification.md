```mermaid
stateDiagram-v2
    [*] --> INIT : Start-up Server
    INIT --> WAITING_FOR_PLAYERS : Socket Binds Successfully

    WAITING_FOR_PLAYERS --> WAITING_FOR_PLAYERS : First CONNECT (LOBBY_WAIT)
    WAITING_FOR_PLAYERS --> GAME_START : Client 2 CONNECT received
    GAME_START --> PLAYER_TURN : Send roles, first turn, and scores

    PLAYER_TURN --> EVALUATE_MOVE : Receive MOVE
    EVALUATE_MOVE --> PLAYER_TURN : Invalid move (send ERROR)
    EVALUATE_MOVE --> PLAYER_TURN : Valid nonterminal move (broadcast STATE_UPDATE)
    EVALUATE_MOVE --> GAME_OVER : Connect Four or full-board draw
    PLAYER_TURN --> TEMPORARILY_DISCONNECTED : Unexpected socket loss
    TEMPORARILY_DISCONNECTED --> PLAYER_TURN : Same alias reconnects (STATE_RESUME)
    TEMPORARILY_DISCONNECTED --> GAME_OVER : 60-second grace period expires
    PLAYER_TURN --> GAME_OVER : Intentional DISCONNECT (forfeit)

    GAME_OVER --> CLEANUP : Game Ends and Results are Displayed
    CLEANUP --> WAITING_FOR_PLAYERS : Release active game room
    CLEANUP --> [*] : Server Process Terminated
```

### State 1: INIT
* **Description:** The system starts and binds a listening socket to the specified server port.
* **Transition Trigger:** Successful network socket binding pushes the server into the listening and waiting state.

### State 2: WAITING_FOR_PLAYERS
* **Description:** The server enters a listening state waiting for connection requests over the raw TCP socket.
* **Handling Logic:**
  * When **Client 1** connects and sends a valid 'CONNECT' payload, the server stores their player properties, and replies immediately with a 'LOBBY_WAIT' packet. The server remains in this state.
  * When **Client 2** connects and sends their 'CONNECT' payload, the server pairs the two users together,  and advances to the next state.

### State 3: GAME_START
* **Description:** The server initializes the empty 6-row by 7-column board, assigns `player_1` as X and `player_2` as O, and sets `player_1` as the active player.
* **Handling Logic:** The server sends `GAME_START` with player assignments, active turn, and scores. The clients initialize their empty boards locally.

### State 4: PLAYER_TURN
* **Description:** Each player's worker thread receives messages; the game accepts moves only from the player whose role matches `active_player`.
* **Handling Logic:**
  * A `MOVE` from the active player is evaluated by the game. A move from the other player receives an `ERROR` of type `out_of_turn`; the board and active turn remain unchanged.
  * If a socket closes unexpectedly, the server marks that player `TEMPORARILY_DISCONNECTED` and preserves the board, scores, and active turn for 60 seconds. Reconnecting with the same alias replaces the socket and broadcasts `STATE_RESUME`. An intentional `DISCONNECT` forfeits immediately.

### Temporary State: TEMPORARILY_DISCONNECTED
* **Description:** The player socket has closed unexpectedly, but the game room and all match state remain available during the 60-second reconnection grace period.
* **Handling Logic:** A `CONNECT` request with the disconnected player's alias replaces the old socket and broadcasts the current board, scores, turn, and role assignments in `STATE_RESUME` to both player slots. If the deadline expires first, the opponent wins by forfeit and the room is cleaned up.

### State 5: EVALUATE_MOVE
* **Description:** The server validates a move's player ID, active turn, and column, then updates the 6-row by 7-column board. This evaluation is performed inside the game handler rather than a separate worker state.
* **Handling Logic:**
  * **Invalid Move:** Columns outside `0` through `6`, full columns, mismatched player IDs, and out-of-turn moves are rejected with an `ERROR`; the active turn is unchanged.
  * **Valid Nonterminal Move:** The server places the piece, changes `active_player`, and broadcasts `STATE_UPDATE` with the board, scores, and next turn.
  * **Terminal Move:** Four connected pieces end the game with `WIN`; a full board without a winner ends it with `DRAW`.

### State 6: GAME_OVER
* **Description:** The active match structure wraps up and calculates finishing scores.
* **Handling Logic:** The server sends both players a `GAME_OVER` payload containing the result (`WIN`, `DRAW`, or `FORFEIT`), winner (empty string for a draw), reason, final board, and scores. A win or forfeit scores 1-0; a draw scores 0.5-0.5.

### State 7: CLEANUP
* **Description:** The server releases the completed game room and its player connections.
* **Handling Logic:** The server closes both game sockets and clears the active game room. The listening socket remains open so another pair can connect.