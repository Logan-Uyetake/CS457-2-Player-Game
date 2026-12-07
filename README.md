# CS457 2-Player Connect Four

A terminal-based Connect Four game for two players over TCP. The server
validates moves, maintains the authoritative 6-row by 7-column board, and
broadcasts state using newline-delimited JSON. The server supports one active
game at a time and uses a worker thread for each client connection.

## Requirements

- Python 3 (Python 3.10+ recommended)
- No third-party Python packages; the application uses the standard library.
- A TCP connection from each client to the server. For play across machines,
  allow the selected server port through the host firewall.

## Setup

Clone or download the repository, then open a terminal in the repository root.
An optional virtual environment can be created and activated with:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

On macOS or Linux, activate it with:

```sh
source .venv/bin/activate
```

There are no dependencies to install.

## Run a Game

Start the server in one terminal:

```sh
python src/server.py --port 8080
```

Connect two clients from separate terminals. For local play:

```sh
python src/client.py --hostname localhost --port 8080 --name Alice
python src/client.py --hostname localhost --port 8080 --name Bob
```

For play from another machine, replace `localhost` with the server's IP address
or DNS hostname. The server binds to `0.0.0.0` and listens on the selected port.

The first player to connect plays X and takes the first turn. On your turn,
enter a column from `0` through `6`; enter `q` to forfeit.

If a client loses its connection unexpectedly during a game, restart it within
60 seconds using the same player name to resume. The server restores the board,
scores, and active turn for both clients. Quitting with `q` is an intentional
forfeit and does not start the reconnection grace period.

## Command-Line Options

### Server

| Option | Required | Description |
| --- | --- | --- |
| `-h`, `--help` | No | Show help and exit. |
| `-p`, `--port` | Yes | TCP port to listen on (1–65535). |

Example: `python src/server.py -p 8080`

### Client

| Option | Required | Description |
| --- | --- | --- |
| `-h`, `--help` | No | Show help and exit. |
| `-i`, `--hostname` | Yes | Server IP address or DNS hostname. |
| `-p`, `--port` | Yes | TCP server port (1–65535). |
| `-n`, `--name` | No | Player name; prompted for if omitted. The server accepts names from 1 to 24 characters. |

Example: `python src/client.py -i localhost -p 8080 -n Alice`

## Tests

Run the reconnection tests from the repository root:

```sh
python -m unittest discover -s tests -v
```

## Repository Layout

```text
.
├── README.md
├── sow_template.md
├── docs/
│   ├── ai_prompts.md
│   ├── concurrency_design.md
│   ├── diagrams/
│   ├── fsm_specification.md
│   ├── protocol_blueprint.md
│   └── sprint_4_deliverables/
├── src/
│   ├── client.py
│   ├── gamestate.py
│   ├── protocol_handler.py
│   └── server.py
└── tests/
    └── test_reconnection.py
```

## Implementation Notes

- The client resolves hostnames through DNS and reports lookup failures.
- Protocol framing and schema validation are implemented in
  `src/protocol_handler.py`; board rules are in `src/gamestate.py`.
- Protocol, state-machine, and concurrency details are documented under
  `docs/`.
- Router-based deployment information is in `sow_template.md`.
