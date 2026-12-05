# HEOS CLI protocol: reference for Denon Connect

Source: *HEOS CLI Protocol Specification*, version 1.17 (Denon, Oct 2021), kept in `docs/specs/heos-cli-protocol-1.17.pdf`. This page paraphrases it; the PDF is the authority. Sections 1 to 6 describe the spec only; what a read-only check on an AVR-X3700H found is in the live check at the end. Where the spec is silent, this page says so rather than guessing, and anything that comes from outside the spec is labelled.

Why this matters: Denon's FY21 and later AVR documents send network operations (the old telnet `NS***` commands) to the HEOS CLI. `docs/SPEC.md` settles on a small HEOS client for now-playing and transport on network sources (milestone 4). Grouping and browsing stay out of scope (the core HEOS and Music Assistant integrations own them).

## 1. Transport

| Topic | What the spec says |
| --- | --- |
| Port and protocol | TCP port **1255**, described as a "telnet connection": plain text, no TLS, no authentication. |
| Discovery | UPnP SSDP; M-SEARCH search target `urn:schemas-denon-com:device:ACT-Denon:1`. The IP can also be set statically. |
| Command framing | One command per line, ended by CR LF (`\r\n`). Format: `heos://command_group/command?attr1=value1&attr2=value2`. |
| Response framing | One JSON object per line, ended by CR LF. |
| Encoding | The spec says "human readable (ascii)". In both commands and JSON responses the three characters `&`, `=` and `%` inside values are percent-encoded as `%26`, `%3D`, `%25`. Strings echoed from earlier responses are already encoded. Character set for non-ASCII titles is not stated (**unclear**; assume UTF-8 and test). |
| Response shape | `{"heos": {"command": "group/command", "result": "success"\|"fail", "message": "..."}, "payload": ...}`. `payload` is omitted by some commands. Some reply examples add an `options` array. |
| The `message` string | A query string of `key=value` pairs joined by `&`. It echoes the arguments you sent and, for simple getters, carries the answer (for example `pid=..&state=play`). The spec warns that new keys and new payload objects may appear later, so parse tolerantly. |
| Failure | `result` is `fail` and `message` is `eid=<code>&text=<text>&<echoed arguments>`. Codes are in the table below. |
| Correlation | Responses carry no request id. Match on `heos.command` plus the echoed arguments in `message`. For browse commands only, you may add a custom `SEQUENCE=<number>` argument, which is echoed back; the spec does not say it works on other commands. |
| "Command under process" | If data is not ready yet (mainly browse and search against remote services), the first reply has `result: success` and `message: "command under process"` with no payload. The real reply follows later with the same command name. A client must treat the first as provisional. Not expected for the player commands we need, but the parser must handle it. |

### Change events

| Topic | What the spec says |
| --- | --- |
| Default | **No events are sent** until the controller sends `heos://system/register_for_change_events?enable=on`. Send `enable=off` to stop them. |
| Scope | Not stated whether registration is per connection or global. The spec's advice to use "one connection to listen for change events and one to handle user actions" implies it is per connection (**unclear**; verify). |
| Delivery | Unsolicited JSON lines whose `heos.command` starts with `event/`. They have no `result` field and no payload; all data is in `message`. They can arrive between a command and its reply, so route by the `event/` prefix. |
| Initial burst | The first connection wakes the CLI from a dormant mode, and it "spews" events while it discovers players. |
| Suggested start-up order (from the spec) | (1) send register `off`, (2) sign in if credentials exist (we will not), (3) run the Get commands for players, state, volume, now playing, (4) send register `on`. |

### Connection limits, timing, keep-alive

| Topic | What the spec says |
| --- | --- |
| Connection limit | **32** simultaneous sockets per speaker. There is no 5-connection limit in this spec. |
| Which device to connect to | One socket to any one HEOS speaker controls the whole HEOS system. The spec recommends not opening sockets to every speaker. Multiple sockets to one speaker are explicitly allowed. |
| Dormant mode | The CLI module sleeps until the first socket opens and then needs time to discover players, so early player commands can fail. If you reconnect often, "keep an idle connection" so it does not go dormant again. |
| Keep-alive | `heos://system/heart_beat` exists and returns an empty success. The spec gives **no interval and no idle timeout**; it does not say the speaker closes idle sockets. |
| Throttling | None documented: no minimum gap between commands, no rate limit. The only back-pressure is error 13 (processing previous command) and error 16 (too many commands in queue), so a client should serialise commands and not burst. |
| Timeouts | No response time is stated anywhere (**unclear**). The telnet figures in `docs/SPEC.md` (200 ms, 5 s) do not apply. |
| Account changes | Changes made in the HEOS app do not appear on an open CLI session until the controller signs in again. Not relevant to player status. |

## 2. Finding the receiver's player ID (pid)

| Fact | Detail |
| --- | --- |
| What a pid is | The id every `player/` command takes. It is "unique" and only learned by calling `player/get_players` after connecting. The spec shows no way to compute it. |
| Lookup | `heos://player/get_players` returns every player in the HEOS system, not only the one connected to. Per player: `name`, `pid`, `model`, `version`, `network` (`wired`, `wifi`, `unknown`), `lineout` (1 variable, 2 fixed), `control` (only when lineout is fixed), `serial` (only when the device has a valid one; added in spec 1.10), and `gid` (only when the player is in a group). |
| No IP field | The spec lists no IP address in the player record. The X3700H's record has an `ip` field anyway (live check below). |
| Matching options | (a) Connect to the receiver's own IP and, if only one player is returned, use it. (b) If several players are returned (a multi-room system), match on `serial`, then `model`, then `name`. |
| Serial relation | The spec does not say whether `serial` equals the serial reported by the receiver's UPnP description (see `docs/SPEC.md`), its MAC, or something else. On the X3700H it equals the UPnP serial (live check below). |
| Name relation | **Unclear.** `name` is the HEOS friendly name, which the HEOS app sets. The spec does not say it equals the friendly name in the receiver's HTTP or telnet data. |
| Stability | The spec does not say whether a pid survives reboot, firmware update or a HEOS re-setup. Store the serial as the identity and re-resolve the pid on every connection. |
| Players changed | Event `event/players_changed` signals the player list changed; re-run `get_players`. |
| Which player did I connect to? | Not stated. The `system/reboot` command acts on "the HEOS device to which the controller is connected", but no command tells you which one that is. |
| Type of pid | The spec's JSON examples quote pids as strings, but its usage examples use bare numbers (`pid=1`). Parse tolerantly. Real devices are not covered by this document. |

## 3. Commands and events in scope

All commands start `heos://`. `pid` is the player id from section 2. Replies for the getters below are in `message`, not `payload`, unless noted.

### Player state and transport

| Command | Syntax | Parameters | Reply |
| --- | --- | --- | --- |
| Get play state | `player/get_play_state?pid=P` | none | `message`: `pid=P&state=<state>` |
| Set play state | `player/set_play_state?pid=P&state=S` | `state`: `play`, `pause`, `stop` | `message` echoes `pid` and `state`. The spec says a group's state can be controlled by sending to any member. |
| Play next | `player/play_next?pid=P` | none | `message`: `pid=P` |
| Play previous | `player/play_previous?pid=P` | none | `message`: `pid=P` |
| Get now playing | `player/get_now_playing_media?pid=P` | optional `id` (service options 11 thumbs up, 12 thumbs down, 19 add station to favourites) | `payload`, see next table |
| Get play mode | `player/get_play_mode?pid=P` | none | `message`: `pid=P&repeat=<r>&shuffle=<s>` (the spec's example has a stray double `&`) |
| Set play mode | `player/set_play_mode?pid=P&repeat=R&shuffle=S` | `repeat`: `on_all`, `on_one`, `off`; `shuffle`: `on`, `off` | `message` echoes both |

The spec does not list the values that `get_play_state` can return. Assume the same three as set; also verify what it reports while buffering.

Next and previous depend on the source: the spec's service table shows previous is not supported for stations on several services, and error 17 (reached skip limit) can occur. Both commands act on the queue, and neither takes a queue position, so a queue lookup is not needed for them. `qid` in now-playing is the queue id of the current item; `player/get_queue` and `player/play_queue?pid=P&qid=Q` exist for jumping to a specific item but are queue editing territory, not needed.

### Now-playing payload (`get_now_playing_media`)

| Field | Present for | Meaning |
| --- | --- | --- |
| `type` | all | `song` or `station`. |
| `song` | both | Track title. |
| `album` | both | Album. |
| `artist` | both | Artist. |
| `image_url` | both | Artwork URL (separate from the telnet-era `/NetAudio/art.asp-jpg`). |
| `station` | station only | Station name. |
| `mid` | both | Media id. |
| `qid` | both | Queue id of the item. |
| `sid` | both | Source id. 1024 local media, 1025 playlists, 1026 history, 1027 aux inputs, 1028 favourites; 1 to 18 are streaming services (see spec section 1.1). |
| `album_id` | song only (spec shows it only in the song example) | Album id. |
| `options` | station example | Service option list (id and name pairs) for thumbs and favourites. |

Not in the payload: track duration and position (they arrive only through the progress event below, and the spec has no getter), and the service name (map `sid`). What the payload holds when the AVR is on a non-network input such as HDMI is **not documented** (the spec only says that playing an aux input causes a now-playing change event).

### Volume and mute

| Command | Syntax | Parameters | Reply |
| --- | --- | --- | --- |
| Get volume | `player/get_volume?pid=P` | none | `message`: `pid=P&level=<n>` |
| Set volume | `player/set_volume?pid=P&level=N` | `level` 0 to 100 | echoes `pid`, `level` |
| Volume up | `player/volume_up?pid=P&step=N` | `step` 1 to 10, default 5 | echoes `pid`, `step` |
| Volume down | `player/volume_down?pid=P&step=N` | `step` 1 to 10, default 5 (the spec's table mislabels it `level`) | echoes `pid`, `step` |
| Get mute | `player/get_mute?pid=P` | none | `message`: `pid=P&state=<on\|off>` |
| Set mute | `player/set_mute?pid=P&state=S` | `state`: `on`, `off` | echoes both |
| Toggle mute | `player/toggle_mute?pid=P` | none | `message`: `pid=P` |

Interaction with the AVR's own telnet volume: **the spec says nothing.** It does not state whether the HEOS 0 to 100 scale is the AVR's main-zone master volume, how it maps to the AVR's 0 to 98 half-step scale and 80 = 0 dB, whether it is the same control as `MV`, or whether it follows zones 2/3 or a fixed lineout. The `lineout` field (variable or fixed) hints that a fixed-output player may ignore volume, but that is an inference. Integer levels also cannot express half steps. Treat telnet `MV` and `MUTE` as the only volume source of truth until a live test proves otherwise.

### Events that matter

Every event is `{"heos": {"command": "event/...", "message": "..."}}`.

| Event (`heos.command`) | `message` fields | Use |
| --- | --- | --- |
| `event/player_state_changed` | `pid`, `state` | Play, pause, stop. |
| `event/player_now_playing_changed` | `pid` | Metadata or source changed. Carries no data: re-run `get_now_playing_media`. |
| `event/player_now_playing_progress` | `pid`, `cur_pos`, `duration` (milliseconds) | Position updates. Frequency not stated. |
| `event/player_playback_error` | `pid`, `error` (text, "can be shown to the user") | Playback failure. |
| `event/player_queue_changed` | `pid` | Queue changed; only needed if next/previous availability is derived from the queue. |
| `event/player_volume_changed` | `pid`, `level`, `mute` (`on`/`off`) | Volume and mute together. Separate mute events were removed in spec 1.7. |
| `event/repeat_mode_changed` | `pid`, `repeat` | Repeat changed. |
| `event/shuffle_mode_changed` | `pid`, `shuffle` | Shuffle changed. |
| `event/players_changed` | none | Re-fetch the player list (pid may change). |
| `event/sources_changed` | none | Music source list changed; only relevant to browsing. |

Also defined but outside our needs: `event/groups_changed` (the spec's own revision note says group_changed was removed in 1.7, yet section 5.3 still lists it, so it is inconsistent), `event/group_volume_changed` and `event/user_changed`.

### Error codes

| Code | Meaning | Code | Meaning |
| --- | --- | --- | --- |
| 1 | Command not recognised | 10 | User not found |
| 2 | Invalid id | 11 | Internal error |
| 3 | Wrong number of arguments | 12 | System error (`syserrno` follows) |
| 4 | Requested data not available | 13 | Processing previous command |
| 5 | Resource not currently available | 14 | Media cannot be played |
| 6 | Invalid credentials | 15 | Option not supported |
| 7 | Command could not be executed | 16 | Too many commands in the queue |
| 8 | User not logged in | 17 | Reached skip limit |
| 9 | Parameter out of range | | |

### Other commands that touch the receiver (noted, not required)

`browse/play_input?pid=P&input=inputs/...` selects an AVR input through HEOS (the spec lists names such as `inputs/hdmi_in_1`, `inputs/bluray`, `inputs/game2`, `inputs/tv`, `inputs/aux1`). It overlaps with telnet source selection; keep telnet `SI` as the source control. `player/set_quickselect`, `play_quickselect` and `get_quickselects` (ids 1 to 6) are marked "LS AVR only"; whether the X3700H counts as one is unclear, and telnet already has quick select.

## 4. Out-of-scope command groups

| Group | Commands (names only) |
| --- | --- |
| System | `check_account`, `sign_in`, `sign_out`, `reboot`, `prettify_json_response` |
| Group | `get_groups`, `get_group_info`, `set_group`, `get_group_volume`, `set_group_volume`, `group_volume_up`, `group_volume_down`, `get_group_mute`, `set_group_mute`, `toggle_group_mute` |
| Queue editing | `get_queue`, `play_queue`, `remove_from_queue`, `save_queue`, `clear_queue`, `move_queue_item` |
| Browse | `get_music_sources`, `get_source_info`, `browse`, `get_source_search_criteria`, `search`, `play_stream` (station, preset, URL), `add_to_queue` variants, HEOS playlists and history commands, album metadata, `set_service_option` |
| Other | `player/check_update` (firmware), quick selects, `get_player_info` (single-player form of `get_players`) |

## 5. Version notes

| Item | Relevance |
| --- | --- |
| 1.7 | Source ids added; unused events dropped (`source_data_changed`, `group_changed`, `player_mute_changed`, `group_mute_changed`). Mute now arrives in the volume event. |
| 1.6, 1.12 | AVR input names added, later expanded. Only the `play_input` list; no AVR-specific player or volume behaviour is described anywhere. |
| 1.8 | "LS AVR only" quick select commands. |
| 1.10 | `serial` added to `get_players` and `get_player_info`. Useful for identity; older firmware may lack it. |
| 1.15 | List of common system errors added. |
| 1.17 (latest) | Only input names changed: analog inputs renamed or added, `aux_8k`, `tv`, `game2`, `optical_in_3`. The last row's firmware label is 2.41.140. Table layout is garbled in extraction, so exact dates per row are uncertain. |
| Receiver generations | The spec never names a receiver model or FY, and does not say which HEOS firmware an AVR-X3700H runs. There is no minimum firmware per command, so "does the X3700H support X" cannot be answered from this document. |
| Spec age | The text was last revised in 2021; later firmware may differ. The spec's own caveat on forward compatibility (new `message` keys, new payload objects) applies. |

## 6. Recommendation (the author's, not the spec's)

**Decision gate first.** Per `docs/SPEC.md`, check whether `NSE` lines arrive on the X3700H. The HEOS route is only worth building if they do not, or if they lack fields we want (artwork, progress, transport). Done: none arrived in 80 s of Spotify (`docs/PROTOCOL.md` section 6), so the HEOS route is chosen. `NSE` was never queried.

**What a minimal client needs**

| Piece | Notes |
| --- | --- |
| One TCP connection to port 1255 on the same host the user already entered | No separate discovery needed. |
| Line reader | CR LF framing, JSON decode, percent-decode values, route `event/` lines separately from replies. |
| Request/reply matching | Serialise commands, one in flight, match on `heos.command`. Treat `command under process` as provisional. Time out after a few seconds (the spec gives no figure). |
| Start-up | `register_for_change_events enable=on` after the first `get_players`. Optionally send `off` first, as the spec suggests. |
| Identity | `get_players`, pick the player by `serial`, then `model`, then `name`; keep only one player if only one is returned. Re-resolve on `players_changed` and on reconnect. |
| Read set | `get_play_state`, `get_now_playing_media`, `get_play_mode`; plus `get_volume`/`get_mute` only if wanted for diagnostics. |
| Write set | `set_play_state`, `play_next`, `play_previous`, optionally `set_play_mode`. Confirm via the matching event or the reply. |
| Keep-alive | Reconnect with backoff (as for telnet); optionally send `heart_beat` periodically since the spec leaves idle behaviour unstated. |
| Library placement | A separate `heos.py` module in `pydenonconnect`, with no Home Assistant imports and a fake HEOS server in the tests. |

**Scope limits.** Do not send `sign_in`, `sign_out`, `reboot` or anything in the out-of-scope table. Leave volume and mute to telnet. Skip groups entirely, but if the player has a `gid`, remember that transport commands on a grouped player act on the group.

**Risks**

| Risk | Detail |
| --- | --- |
| Shared CLI with the core HEOS integration | Up to 32 sockets are allowed, so a second connection should not be refused. The risk is not the limit but duplication: two integrations will each create a media player for the same receiver, and both can send transport commands. Account events (`user_changed`) and sign-in state are system-wide in effect; never touch them. |
| Duplicate entities | Expose now-playing as attributes and transport on the one Denon Connect `media_player`, and tell users in the README that the HEOS integration's entity is separate. Do not try to merge them. |
| Dormant CLI and start-up burst | Early commands may fail; expect a burst of events on connect. Retry `get_players` with a short backoff. |
| Identity ambiguity | The spec does not say how `serial`/`name`/`model` relate to our telnet and HTTP identifiers. On the X3700H `serial` matches the UPnP serial (live check below). |
| Source mismatch | On a non-network input, now-playing may be empty or stale. Gate the HEOS data on the telnet source being a network source (`NET`, `USB`, `IRADIO`, `SERVER`, `FAVORITES`, `HEOS`, `BT` etc. per the telnet tables). |
| Unbounded event stream | Events for every player in the HEOS system arrive on the connection; filter by our pid. Progress events could be frequent, so rate-limit state writes. |
| Spec gaps | No timeouts, no throttle rule, no encoding statement, no value list for `get_play_state`. Do not rely on any of them being safe. |

**To verify on a real AVR-X3700H** (queries only unless noted; follow the read-first-and-restore rule in `docs/SPEC.md`)

1. Port 1255 accepts a connection, and whether `NSE` lines arrive over telnet at all.
2. `get_players` output: how many players, the exact `name`, `model`, `serial`, `network`, `lineout` and `pid` types, and how `serial` compares with the UPnP serial, the MAC and the telnet-visible name.
3. Whether the pid changes after a receiver reboot or a HEOS re-setup.
4. Whether registration is per connection (open two sockets, register one, check which receives events).
5. `get_now_playing_media` content with a streaming source, USB, Bluetooth, and a non-network input such as HDMI; whether `album_id`, `station` and `image_url` appear, and whether `image_url` is fetchable from Home Assistant.
6. Frequency and conditions of `player_now_playing_progress`.
7. Values `get_play_state` returns, including transitions (buffering, between tracks).
8. `get_volume` and `get_mute` against telnet `MV` and `MUTE`: same scale, same zone, does a HEOS set show up as a telnet event and vice versa, and what happens on a fixed `lineout`.
9. Which transport commands the receiver accepts per source, and the error codes it returns when it refuses (15, 17, 7).
10. Behaviour when the core HEOS integration is connected at the same time (events duplicated to both, no refusals).
11. Idle timeout: how long an unused socket survives with and without `heart_beat`.
12. Character encoding of titles with non-ASCII text.

## How `pydenonconnect` uses it

`lib/pydenonconnect/heos.py` follows section 6. Choices the spec left open:

- Replies are matched by command name and the echoed `pid`, one command in flight at a time, with a 5 s timeout. A second "command under process" doesn't restart it.
- `&`, `=` and `%` are decoded in payload strings as well as in `message`, since the spec says these fields are encoded; other escapes such as `%20` in an image URL are left alone.
- The player is chosen by serial, then by the record's `ip` field, then as the only player. It's resolved on every connection and on `players_changed`, never cached.
- With no line for 60 s it sends `heart_beat` and reconnects if that gets no reply. Reconnects back off from 1 s to 60 s.
- Play state changes only from events, not from a command's reply, which just echoes what was sent: `player_state_changed` follows this connection's own `set_play_state` too. Repeat and shuffle change from their events and from a successful `set_play_mode` reply, because the receiver sends no event for this connection's own `set_play_mode` (live test below).
- On disconnect, now playing is cleared, so stale data never shows.
- Home Assistant shows HEOS data only while the telnet input is `NET`.

## Live check on the AVR-X3700H (2026-12-01)

Queries only, plus `register_for_change_events`, on firmware 3.139.175 \[LIVE-A\].

| Question | Answer |
| --- | --- |
| Port 1255 | Accepts a connection and answers in standby too. |
| `get_players` | One player. `pid` is a bare JSON number. The record has an `ip` field (not in the spec) equal to the receiver's address, and `serial` equals the serial in the receiver's UPnP device info, so either identifies it. `name` is the HEOS friendly name with a trailing space; strip it. `lineout` is 0, a value the spec doesn't list. |
| pid after a reboot | Not tested: a reboot is beyond a read-only check. Resolve the pid by serial on every connection. |
| Now-playing on a non-network input | Returns the last network track (here a Spotify track, `type` `station`, with `image_url`, `mid`, `qid` and `sid` 4) with play state `stop`, both on Media Player and in standby. It's stale: show HEOS data only while the telnet source is a network source. |
| Album art | The Spotify `image_url` (`i.scdn.co`) loads from the Home Assistant host: HTTP 200, JPEG. |
| Volume and mute | Off the network input, `get_volume` reads 0 and `get_mute` reads `on`. On `NET` the volume event carried 57, the receiver's master volume on its 0 to 98 scale, with the telnet mute. Keep volume and mute on telnet. |
| Switching to `NET` | **Resumes playback** of the last track: `player_state_changed` to `play`, `player_now_playing_changed`, and a progress event with `duration` in milliseconds. Switching away sends `stop` and volume 0. Selecting the network input from Home Assistant will restart whatever played last. |
| Events | None arrive until `register_for_change_events?enable=on`. With it, input changes produced the events above within about a second. |

## Live test on the AVR-X3700H (2026-12-05)

Transport through `pydenonconnect`, with Spotify on `NET`, restored afterwards \[LIVE-A\].

| Command | What followed |
| --- | --- |
| `player/set_play_state` `play` from standby, on Media Player | Reply, then the receiver switched to `NET` by itself (telnet `SINET` about 3 s later) and played. |
| `player/set_play_state` `pause`, `play`, `stop` | Reply, then `event/player_state_changed` within 0.1 s. Stop on a Spotify station gave `pause` then `stop`. |
| `player/set_play_mode` | Reply echoing both values, and **no** `repeat_mode_changed` or `shuffle_mode_changed` event. |

Items 1 and 2 are done (for `NSE`, only by listening: `docs/PROTOCOL.md` section 6). Items 5 and 8 are partly done: now-playing was read on Spotify and on a non-network input, but not on USB or Bluetooth; volume was compared, but not whether a HEOS set shows up on telnet or what a fixed `lineout` does. Items 3 (pid after a reboot), 4, 6, 7, 9, 10, 11 and 12 are still open.
