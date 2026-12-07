## Application Protocol Blueprint

## 1. TCP Stream Framing and Boundary Handling
**Framing Mechanism:** Newline-delimited (`\n`) JSON payloads

**Receiver Extraction Logic:** The receiver appends bytes from `recv()` to its
buffer and extracts every complete newline-framed JSON message. Any trailing
bytes without a newline remain buffered until the next socket read. Each
complete frame is decoded as UTF-8, parsed as JSON, and schema-validated.

**Wire Byte Stream Example:** (Back-to-Back Messages)
```json
{"msg_type":"CONNECT","player_id":"Player_Name","timestamp":1727000000}\n{"msg_type":"LOBBY_WAIT","server_message":"Waiting for player 2 to connect...","timestamp":1727000000}\n
```

## 2. Connection Termination and Socket Lifecycle Management
### Graceful Application Disconnection
When a player intentionally quits, the client sends `DISCONNECT`. The server immediately ends the game as a forfeit, sends `GAME_OVER` to both players, and closes the game sockets.

### Abrupt Termination and Network Drop Handling
During an active game, `recv()` returning an empty byte string or a socket error marks that player `TEMPORARILY_DISCONNECTED`. The server retains the board, scores, active turn, and player slot for 60 seconds. A new `CONNECT` using the same alias attaches the new socket and sends `STATE_RESUME` to both player slots. If the player does not return before the deadline, the opponent wins by forfeit. A disconnect while waiting in the lobby removes that waiting player; no game state exists to resume.

## Application Message Types


## CONNECT
**Direction:** Client -> Server

**Purpose:** Client requests to join game room with player alias.

**Format:** JSON Schema
```json
{
  "msg_type": "CONNECT",
  "player_id": "Player_Name",
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type":"CONNECT","player_id":"Player_Name","timestamp":1727000000}\n
```

## LOBBY_WAIT
**Direction:** Server -> Client

**Purpose:** Server notifies Client 1 that it is waiting for Player 2 to connect.

**Format:** JSON Schema
```json
{
  "msg_type": "LOBBY_WAIT",
  "server_message": "Waiting for player 2 to connect...",
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type":"LOBBY_WAIT","server_message":"Waiting for player 2 to connect...","timestamp":1727000000}\n
```

## GAME_START
**Direction:** Server -> Client

**Purpose:** Server notifies both clients that game has started and assigns roles (Player 1 / Player 2).

**Format:** JSON Schema
```json
{
  "msg_type": "GAME_START",
  "payload": {
    "player_1": {
        "player_id": "Player_One",
        "piece": "X"
    },
    "player_2": {
        "player_id": "Player_Two",
        "piece": "O"
    },
    "active_player": "player_1",
    "scores": {
      "player_1": 0,
      "player_2": 0
    }
  },
  "server_message": "Game started. You are X.",
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type":"GAME_START","payload":{"player_1":{"player_id":"Player_Name","piece":"X"},"player_2": {"player_id":"Other_Player","piece":"O"},"active_player":"player_1","scores":{"player_1":0,"player_2":0}},"server_message":"Game started. You are X.","timestamp":1727000000}\n
```

## MOVE
**Direction:** Client -> Server

**Purpose:** The active player submits the column where they want to drop a piece.

**Format:** JSON Schema
```json
{
  "msg_type": "MOVE",
  "player_id": "Player_Name",
  "payload": {
    "column": 0
  },
  "timestamp": 1727000000
}
```

**Wire Stream Example:**
```json
{"msg_type":"MOVE","player_id":"Player_Name","payload":{"column":0},"timestamp":1727000000}\n
```

## STATE_UPDATE
**Direction:** Server -> Client

**Purpose:** Server broadcasts updated board state, scores, and active player turn.

**Format:** JSON Schema
```json
{
  "msg_type": "STATE_UPDATE",
  "payload": {
    "board": [
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, "X", null, null, null]
    ],
    "active_player": "player_2",
    "scores": {
      "player_1": 0,
      "player_2": 0
    }
  },
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type":"STATE_UPDATE","payload":{"board":[[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,"X",null,null,null]],"active_player":"player_2","scores":{"player_1":0,"player_2":0}},"timestamp":1727000000}\n
```

## STATE_RESUME
**Direction:** Server -> Client

**Purpose:** Restore a returning player to an active match and synchronize both clients.

**Format:** JSON Schema
```json
{
  "msg_type": "STATE_RESUME",
  "payload": {
    "board": [
      [null, null, null, null, null, null, null],
      [null, null, null, null, null, null, null],
      [null, null, null, null, null, null, null],
      [null, null, null, null, null, null, null],
      [null, null, null, null, null, null, null],
      [null, null, null, "X", null, null, null]
    ],
    "active_player": "player_2",
    "scores": {
      "player_1": 0,
      "player_2": 0
    },
    "player_1": {"player_id": "Player_One", "piece": "X"},
    "player_2": {"player_id": "Player_Two", "piece": "O"}
  },
  "timestamp": 1727000000
}
```

Scores are match points: 0-0 while a game is in progress, 1-0 (or 0-1) for a win or forfeit, and 0.5-0.5 for a draw.

## ERROR
**Direction:** Server -> Client

**Purpose:** Server notifies client of out-of-turn move, invalid coordinates, or malformed message.

**Format:** JSON Schema
```json
{
  "msg_type": "ERROR",
  "payload": {
    "type_of_error": "error type",
    "error_message": "error message"
  },
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type": "ERROR","payload":{"type_of_error":"error type","error_message":"error message"},"timestamp":1727000000}\n
```

## DISCONNECT
**Direction:** Client -> Server

**Purpose:** Client notifies server of intentional departure/quit.

**Format:** JSON Schema
```json
{
  "msg_type": "DISCONNECT",
  "player_id": "Player_Name",
  "payload": {
    "reason": "quit"
  },
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type":"DISCONNECT","player_id":"Player_Name","payload":{"reason":"quit"},"timestamp":1727000000}\n
```

## GAME_OVER
**Direction:** Server -> Client

**Purpose:** Server broadcasts final game outcome (Winner / Draw / Forfeit) and final scores.

`result` is `WIN`, `DRAW`, or `FORFEIT`. `winner` is the winning player's ID
or an empty string for a draw. The `reason` is `connect_four`, `board_full`,
`opponent_forfeit`, or `reconnection_timeout`. Scores are keyed by role and
represent the final match points.

**Format:** JSON Schema
```json
{
  "msg_type": "GAME_OVER",
  "payload": {
    "result": "FORFEIT",
    "winner": "Player_Two",
    "reason": "reconnection_timeout",
    "scores": {
      "player_1": 0,
      "player_2": 1
    },
    "board": [
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null],
        [null, null, null, null, null, null, null]
    ]
  },
  "timestamp": 1727000000
}
```
**Wire Stream Example:**
```json
{"msg_type": "GAME_OVER","payload":{"result":"FORFEIT","winner":"Player_Two","reason":"reconnection_timeout","scores":{"player_1":0,"player_2":1},"board":[[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null],[null,null,null,null,null,null,null]]},"timestamp":1727000000}\n
```