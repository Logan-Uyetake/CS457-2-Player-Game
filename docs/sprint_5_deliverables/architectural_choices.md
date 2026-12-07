# Part B: Architectural Choices

## 1. Architectural Model Selection

### Selected concurrency model: thread-per-connection

The server uses `threading.Thread` for each accepted TCP client. The listening
thread binds the socket, accepts connections, and creates one daemon worker
thread for each accepted socket. Each worker calls `recv()`, maintains its
client's receive buffer, extracts newline-delimited JSON frames, and routes
messages to the lobby or active `Game`.

This choice is the result of the project's constraints and current workload:

1. **Small, asymmetric number of I/O operations.** The application supports one
   active match and normally has only two player sockets plus the listening
   socket.
2. **Simple blocking I/O.** Each worker can block in `recv()` without preventing
   the listening thread or an independent player worker from progressing.
3. **Clear state ownership.** Lobby and active-match state live in `GameServer`
   and `Game`, rather than in a shared event-loop callback graph.
4. **Protocol and reconnection fit existing worker flow.** A worker handles
   `CONNECT`, move validation, deliberate disconnect, and socket-loss cleanup.
   A reconnect replaces the stored socket for the same player role and resumes
   the existing `Game`.
5. **Low implementation complexity.** The server does not need an explicit
   readiness event list or callback dispatch registry to support this classroom
   deployment.

The listening thread is short-lived in its accept responsibility, while each
client worker remains blocked until that connection closes or fails. This is
appropriate for a match-oriented, low-concurrency server. The concurrency
design is implemented by the class boundaries in `src/server.py` and is
described consistently in `docs/concurrency_design.md`.

### Why `select` / `selectors` was not selected

A `select`- or `selectors`-based server would maintain a set of ready sockets
and process each in a single event loop, commonly by:

- registering the listening socket and accepted client sockets;
- waiting for read or write readiness;
- extracting and dispatching complete protocol frames;
- retaining partial receive buffers and pending send buffers by socket.

That model would reduce thread count and eliminate thread scheduling overhead
for many idle connections. It would also require a more substantial rewrite:

- explicit nonblocking socket and send-buffer management;
- an event-loop state machine for partial reads and writes;
- careful handling of `BlockingIOError`;
- a centralized set of socket registrations and cleanup rules;
- timer and reconnection scheduling integrated into event-loop control flow.

Those features provide strong scaling benefits when one process may have
hundreds or thousands of mostly idle sockets. They are not necessary for the
application's stated one-active-match model. `selectors` is therefore a viable
future upgrade for much larger multi-room deployments, but it is not used in
the present codebase.

### Resource overhead

| Area | Thread-per-connection behavior | `select` / `selectors` behavior |
| --- | --- | --- |
| Memory | One OS thread and Python stack are associated with each client worker, in addition to socket and receive-buffer state. | One event-loop thread uses a central readiness structure and per-socket state. Memory generally grows less quickly with idle connections. |
| File descriptors | Each active socket remains open and is serviced independently. | Each socket is still open, but descriptor readiness is delegated to the kernel and registered with the selector. |
| Scheduling | Worker threads may be scheduled even when their clients are idle or blocked in `recv()`. | Readiness events allow a small number of event-loop operations to cover many idle sockets. |
| Timers | `threading.Timer` creates dedicated timer threads for reconnection grace periods. The server uses at most one timer per temporarily disconnected player. | Reconnection deadlines should be checked by an event-loop timeout queue or scheduling structure. |

The overhead is bounded in the current design because the server maintains only
one lobby participant and one active game, and a match normally contains exactly
two connected or temporarily disconnected players.

### Context switching and synchronization

Thread workers provide blocking-network simplicity, but each worker competes for
Python thread scheduling and shared match resources. The code limits contention
by using separate locks for separate resources:

- `GameServer.lock` protects the waiting player and active-game lobby state.
- `Game.lock`, a re-entrant lock (`RLock`), protects board updates, move
  validation, reconnection, and game completion.
- `ClientConnection.send_lock` protects each socket's `sendall()` operation so
  an individual socket receives no interleaved bytes.
- `threading.Timer` instances run reconnection deadlines independently and enter
  `Game._expire_player()` under the game lock.

The `RLock` is appropriate where match methods invoke one another while already
holding the lock. It prevents unnecessary lock-acquisition errors while ensuring
that a move, reconnect, disconnect, or finish operation is serialized. The
send lock is also necessary because `_broadcast()` can invoke
`player.send()` concurrently with worker activity.

The code does not use a `Queue` or a global queue of work items. A queue would
be more useful in a worker-pool or event-driven model, but it would add another
coordination layer that the current two-player design does not need.

### State isolation

Each `ClientConnection` contains socket-specific fields: address, player ID,
role, send lock, active game, and closed state. Match state is isolated in one
`Game` object:

- `GameState` owns the 6-row by 7-column board and active turn;
- `Game` owns player slots, match scores, status, reconnection deadlines, and
  timers;
- `GameServer` owns lobby state and the pointer to the active game.

Workers do not mutate board state without entering `Game.lock`. Unexpected
socket loss changes player status rather than immediately discarding the
`Game`; reconnection replaces the old `ClientConnection` in the role slot and
preserves the authoritative board. This gives reconnection clear state isolation
while allowing a new socket to resume the same match.

### Scalability and architecture limits

The thread-per-connection model scales acceptably for this application and the
expected local/classroom deployment, but it does not scale indefinitely:

- thread and stack overhead grows with every accepted connection;
- OS and Python scheduling add context-switch cost;
- idle player sockets consume threads;
- lock contention increases if the server is expanded to multiple simultaneous
  rooms;
- the server is intentionally restricted to one active match.

The current `GameServer.lock` and `active_game` fields support one lobby match
and would require a room registry and room-specific registration policy for
multiple simultaneous games. A selectors-based event loop could support this
growth more efficiently, especially if event dispatch were decoupled from board
logic and per-room locks were used. The existing authoritative `Game` and
protocol-validation boundaries could be reused, but socket and reconnection
timing code would need to be adapted to readiness events.

## 2. Library Choices and Rationale

The application uses Python's standard library. There are no third-party runtime
dependencies.

| Library / module | Used by | Rationale and protocol/application support |
| --- | --- | --- |
| `socket` | Server and client | Provides TCP/IP sockets, IPv4 addressing, listening and accepting connections, DNS lookup, stream `recv()`/`sendall()` operations, and controlled socket shutdown/close behavior. It is the required transport for the custom application protocol. |
| `argparse` | Server and client | Implements `--port`, `--hostname`, and `--name` command-line interfaces, required-option validation, help text, and clear range errors for invalid ports. |
| `threading` | Server | Implements the thread-per-connection server model. It provides `Thread` for client workers, `Lock` and `RLock` for state synchronization, and `Timer` for reconnection grace periods. |
| `selectors` | Not used | Considered for an event-driven, one-loop alternative that would register sockets and process only ready descriptors. It was not selected for the two-player implementation because of added buffering and callback state. |
| `json` | Protocol handler | Serializes Python dictionaries and parses received UTF-8 JSON objects. It supports the custom nine-message protocol and works with strict schema validation in `protocol_handler.py`. |
| `time` | Server and client | Adds Unix timestamps to protocol messages with `time.time()` and measures reconnection deadlines with `time.monotonic()`. Monotonic time avoids wall-clock adjustments changing grace-period behavior. |
| `sys` | Client | Converts the client return status into a process exit code with `sys.exit()` and permits shell-level success/failure reporting. |
| `typing` | Server, client, protocol handler, tests | Supplies Python type annotations such as `Any`, return types, and socket/message structures. It improves maintainability and static type checking but adds no runtime protocol behavior. |
| `dataclasses` | Game state | `@dataclass` provides a compact `GameState` definition with a board and active player, plus a field factory that initializes a distinct 6 x 7 board for each game. |
| `from __future__ import annotations` | Source modules | Enables postponed evaluation of annotations, allowing forward and mutually referenced types such as `Game` to be described clearly before classes are fully defined. |
| `unittest` | Reconnection tests | Supplies the standard test runner and assertions used to verify reconnection state, reconnection timeout, and final scores. |
| `pathlib.Path` | Reconnection tests | Resolves the repository root and adds the `src` directory to `sys.path` for local test imports. |

### Protocol-specific library support

The standard-library choices work together across the wire protocol:

1. `socket` transfers raw bytes over TCP.
2. `json` decodes JSON objects and encodes compact protocol dictionaries.
3. `protocol_handler.serialize_message()` validates a dictionary and appends
   exactly one newline.
4. `protocol_handler.extract_messages()` searches the receive buffer for
   newline boundaries, handles back-to-back frames and trailing partial frames,
   decodes UTF-8, and applies the strict schema.
5. `threading` lets the server process independent client workers while locks
   serialize the authoritative match state.
6. `time`, `dataclasses`, and `threading.Timer` support reconnection deadlines,
   board state, and automatic forfeit after 60 seconds.
7. `argparse` and `sys` provide consistent command-line setup and process status
   behavior for the server and terminal client.
