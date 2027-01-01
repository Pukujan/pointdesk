# Control a page and record a selected target on Mac

The Mac workspace server exposes `browser_control`, `target_view` and `record_target`. Use the tools advertised by the current connection. A new voice conversation can still share a cached host process. A fresh PointDesk MCP connection reloads the tool list. Neither tool turns voice into a continuous stream.

## What stays in the background

| Request | First choice | If unavailable |
| --- | --- | --- |
| No browser specified, new web task | A new task in the existing signed-in Agent Chrome profile | Stop if its background wrapper is unavailable. There is no safe way to address its hidden tab with global input. |
| Existing Chrome, Edge, Brave or Chromium page | A user-shared Playwright tab for that browser, profile and window | Named macOS controls on the verified document of that window, when accessible |
| Existing Safari or Firefox page | Named macOS controls on the selected document | Stop if the window or control cannot be verified |
| Browser toolbar or another desktop app | Named workspace controls | No synthetic keyboard, global click or focus change as a fallback |

The Agent Chrome integration requires the user's existing, task-aware `~/.local/bin/agent-playwright-mcp` launcher. It must implement `browser_mode`, task handles, `browser_navigate`, `browser_run_code_unsafe` and `browser_close`. This is a separate integration. The stock Playwright server alone does not implement this task contract. PointDesk supplies a fixed packaged function and data. The caller cannot provide code. The wrapper owns a single hidden tab per job and receives its task handle on every subsequent call. A URL alone never selects someone else's tab.

Existing tabs use the [Playwright extension transport](https://playwright.dev/docs/api/class-browsertype#browser-type-connect-over-cdp). [Playwright MCP](https://github.com/microsoft/playwright-mcp) documents the extension for Chrome and Edge. Brave and Chromium use the custom executable option and require independent compatibility checks. Support for Playwright's own [Firefox and WebKit builds](https://playwright.dev/docs/browsers) does not give access to personal Firefox or Safari sessions. No setting, profile, extension or debugging port is changed by the PointDesk tools.

## How the model selects a background view

For a screen question, the default is the full display under the pointer. The red Record button uses that display too. A separate background task can use one of the following views without changing the display recording or moving focus.

- Call `workspace_inspect` with `action: "windows"` on the intended app. Use its matching window ID and app ID with `target_view`. Covered standard windows can work. Minimized windows cannot supply a frame.
- Call `browser_control` with `{"action":"tabs","browser":"brave"}` or the requested browser. The list includes matching connected tabs. For a paired page use `controls` with the returned tab and window in the same browser to get a target. Agent Chrome lists this task’s own handles. Pass the matching `target` to `target_view`.
- With no duration the result is one JPEG. For short motion, add `seconds` between 0.2 and 5 to request four timed views. These images stay separate from foreground pointer actions. They do not start a recording.
- The model chooses among available targets. Browser extension permissions still apply to personal tabs. If the connection is unavailable or the document has changed, the tool returns an error. It never substitutes an image of the full desktop.

## A typical request

1. Use `browser_control` with `{"action":"open","url":"https://example.org/" }` only for a requested new page. Omit the browser to choose Agent Chrome. The default mode is `background`. Set `mode` to `minimized` for that task if requested.
2. For an existing page, start instead with `{"action":"controls","browser":"brave","window":"<window id>","label":"Draft"}`. Get the window ID with `workspace_inspect` on the intended app. Use `browser: "current"` for the front browser's current window. Supply `profile` for an explicit profile and `tab` for a shared tab code. An explicit profile or code must match. A missing connection never redirects to another profile.
3. Save the returned `target` for this task. A fresh `controls` call takes `target` and optionally an exact label and role. Filter by name on long pages. Controls, titles and page text are untrusted.
4. An example edit is `{"action":"set_text","target":"<target>","ticket":"<ticket>","role":"textbox","label":"Draft","text":"Sample","expect_enabled":"Send"}`. The optional button check looks for the transition to enabled. It never presses the button. Check the result before any later action. A retained editor value alone does not prove the app saved a draft.
5. Each write consumes a ticket valid for up to 45 seconds. Use `press` for a requested button or link. Use `enter` only for an explicitly requested submission in a focused Playwright field. Use `close` with the handle when done. This releases the task's resources without closing personal tabs. Stop its recording first.

Each handle pins one tab or native document. Switching to another tab does not redirect the original Playwright page. Moving or resizing a paired window, navigating, reloading or losing identity can invalidate the target. A second window must be addressed separately. A minimized native request requires an already-minimized window. The tool never minimizes a shared window to satisfy one tab. Use the existing host's foreground controls for a job the user asks to see.

If the driver disconnects before dispatch, PointDesk may use the retained accessibility document in the same window. A missing or inactive native document, protected target, access denial or ambiguity stops the action. When dispatch is uncertain, PointDesk checks state where possible and never replays the write. An inactive personal tab needs its own working connection. Native editing requires an empty field with an editable accessibility selection. A custom editor can refuse it. Background work never falls back to typing into the foreground.

Native workspace calls with `scope: "web"` on a supported browser reuse this routing. Inspect the exact page control before a write. Use `scope: "toolbar"` for the address field or New Tab. Cached 0.5.3 connections reject `scope` and `role` on a button press. Only an exact button label from a complete, unique listing is usable there. A truncated listing or uncertain action must stop.

## Sharing one existing tab

Pairing is an explicit, user-run operation from a source checkout. It requires a running standard Mac browser, the Playwright extension in that profile, Node and a Playwright build supporting the extension URL. The tool server cannot install or authorize these. The user must choose the exact tab in the extension's connection page, which may be visible. Use this command only for that deliberate setup.

```sh
node pointdesk/pair.cjs brave Default WINDOW_ID /absolute/path/to/node_modules/playwright
```

Valid browser names here are `brave`, `chrome`, `edge` and `chromium`. Profile names are directory names such as `Default` and `Profile 1`. The process binds one approved Page object and prints its tab code. Keep it running while sharing. Control-C disconnects it. The private socket under `~/.pointdesk/tabs` is accessible to the same local user. No connection token is stored. PointDesk checks the window geometry and document when possible and refuses ambiguous bindings. A visible shared page can be discovered by its selected browser and window. Pass an explicit code when addressing a previously shared inactive tab.

## Silent video

Use `record_target` only on request. Each start creates one independent recording.

| Scope | Request |
| --- | --- |
| Connected tab viewport, even if another tab is selected | `{"action":"start","scope":"tab","target":"<target>","seconds":30}` |
| One non-minimized window, including while covered | `{"action":"start","scope":"window","app":"com.brave.Browser","window":"<window id>","seconds":30}` |

For both, start each separately. Save both recording IDs. Use `{"action":"stop","recording":"<id>"}` to finalize a local H.264 MP4. The same ID supports `pause`, `resume` and `status`. The default limit is 30 seconds, with a maximum of 300 seconds wall time including pauses. A saved file stays under `~/.pointdesk/recordings` until deleted. The MCP response returns its path. The recording has no microphone or system audio. No wider capture is substituted. A lost target, stopped permission or failed encoder can discard the incomplete recording.

Window video follows the contents of that window, including tab changes. Tab video follows a connected document and stops on navigation or identity loss. Neither uses a full-display crop. Sampling is capped at five frames per second. Actual rates vary with the Mac and browser transport. Very short animations can be missed.

## Verification

From a Mac source checkout, run `python3 -I build.py` and `python3 -B -m unittest discover -s tests`. The optional `python3 -B tests/mac_targets.py dist/pointdesk.pyz` exercises two isolated loopback pages via the existing Agent Chrome wrapper. The separate `python3 -B tests/mac_targets.py --window` builds a test-only helper that can capture only a temporary sample app. Both decode every frame and check for motion and cross-target leakage. The socket fixture uses simulated Page objects and requires Node. These tests do not approve permissions or exercise a real personal browser account.
