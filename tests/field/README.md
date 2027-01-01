# PointDesk on a real Mac

This harness answers two different questions. Did a real model understand a request? Did the intended application actually change? A generated plan never counts as delivery. The native app emits a receipt from its own Calculate handler. Browser checks require a trusted edit, a retained value, a newly enabled button, a rendered receipt and one matching POST to a local-only server.

These are opt-in Mac exercises. They require the installed app, local speech assets, the owner's existing provider connections and an authorized test window. They make real model calls. Do not run them as part of ordinary CI or on a personal form. Use an empty test output directory for a new campaign. The raw output stays under `.build/matrix`. Each case has a fixed input and every output log uses exclusive creation.

## What runs in parallel

- `conversation.cjs` interrupts real streamed replies and verifies note recall, chat selection and deletion across independent, temporary accounts.
- `onboarding.py` builds a throwaway app from the Mac UI sources. It loads the installed web resources, selects an API preset, tests the connection and checks the saved waveform path. Generated PCM enters the local speech pipeline. Generated frames enter the H.264 encoder, history and replay bridge. The driver never requests a real microphone or a display.
- `components.py` exercises the toolbar, drawing, access state, speech and a separate WebKit setup simulation. Its access switch has a temporary root. `offline.py` tests callbacks and lifecycle with local fixtures, then Codex discovery in a fresh sandbox with network access denied. Neither confirms live sign-in.
- `reopen.py` dismisses the actual welcome page in a temporary bundle, rejects invalid custom API settings before any connection and checks the launch choice in a second process. `capacity.cjs` exercises the installed session limits with synthetic notes and chats.
- `replay.py` gives the packaged MCP server a private Swift video buffer in a disposable home. Its generated video and audio exercise the replay protocol through expiry. `alternatives.py` and `phrasings.py` use local generated audio to measure numeric errors. They never play speech, access the microphone or issue actions.
- `run.cjs` checks the installed Quick Tasks worker. Its image source is synthetic. The main matrix reuses one real transcription per utterance so that a changed provider or view can be compared against identical words. `stage.py` creates an AppKit window under a random bundle ID. A forwarding helper restricts named input to that app. Only the test harness limits dispatch to the expected operations. The model receives the same tools as the app.
- `local.py` produces real local answers. `mcp.py` parses those answers as data and runs the valid ones through the packaged MCP tools in a second AppKit window. This is an adapter, not a test of the model autonomously choosing tools.
- `browser_plans.cjs` uses the installed model clients to propose edits against the fixed sample schema. `browser.py` uses only the packaged browser router and task-scoped Playwright connections. Each visibility mode owns its own background target. A test-only loopback server checks the destination and the exact synthetic value. A Chrome activation stops the observer, even if another process caused it.

## Automatic background selection

Start `python3 -IB tests/field/stage.py "$APP" proof` with `APP` pointing to a configured PointDesk.app. The disposable app is opaque, has a unique identity and stays outside the desktop. In a second shell run `python3 -IB tests/field/proof.py Demo1 nano "$APP"` and check the receiver’s 338 result before the window test. Use a new run label for each trial.

- `node tests/field/target_view.cjs "$APP" window nano /tmp/pointdesk-receipt.jpg` asks the model to find the app, read the actual window and identify the result.
- `node tests/field/target_view.cjs "$APP" tabs nano /tmp/pointdesk-maple.jpg` supplies two loopback pages in separate background tasks. Only a matching handle and the correct visual answer pass.
- `node tests/field/quick_browser.cjs "$APP" nano` requires the model to operate a disposable form in the background and checks a single independent receipt and asks the model to recall the entered value without using the desktop again.

A proof run whose label starts with `window` captures a moving test window via ScreenCaptureKit. It deliberately avoids personal desktop pixels. It cannot verify a full-display grant. The speech in these movies is generated locally.

With a fresh proof fixture running, use a unique label starting with `windowFlow` for the full sequence. This joins the window check to the Mac form, a spoken follow-up, stopping, reopening with the saved model and keyboard input. The fixture checks exactly one calculation. It rejects a new desktop request or outgoing image during follow-up. The movie exporter decodes both the clip and sampled images submitted to the model to check that red preceded green. Only generated images from this isolated worker are written.

```sh
python3 -IB tests/field/proof.py windowFlowSample nano "$APP" > .build/matrix/windowFlowSample.log 2>&1
python3 -IB tests/field/movie.py windowFlowSample Nano-sample
```

Set `PD_SESSION_PRESET=nano` or `PD_SESSION_PRESET=flash` to restrict `conversation.cjs` to that provider. By default the two presets alternate.

## Reproducible inputs

The four JSON schedules are the original frozen test inputs. Their digests are checked by `cases.py`. They are now public to this workspace and should not be described as unseen in a later run. For each record the second case swaps the inputs or increases one operand. The color and motion order reverse. The full pass rule requires matching inputs, a receipt containing the product and the requested visual answer when applicable.

```sh
mkdir -p .build/matrix/parallel
python3 -IB tests/field/cases.py additional
xcrun swiftc -parse-as-library tests/field/stimuli.swift -o .build/matrix/stimuli
.build/matrix/stimuli .build/matrix
xcrun swiftc -parse-as-library -swift-version 5 native/menu/Speech.swift native/menu/Transcription.swift tests/field/decode.swift -o .build/matrix/decode
.build/matrix/decode .build/matrix/additional
```

## Isolation and recovery

The Node and Python drivers use one test-only file lock around mutations. They never acquire or reset the application's own input lease. Native tests hold the queue through the receiver check. Each browser client is the sole writer to its own disposable page and releases the queue while reading back the result. A waiting job still checks access before input. High load delays new cases. The master switch and input guards remain authoritative.

A stopped driver leaves its ledger in place. Check the recorded receiver state, the last completed index and the unique test window before starting any *unissued* cases. A timeout may follow a dispatched action. Keep it unverified. Never resubmit failed or uncertain input. Browser continuation accepts prior run labels with `--exclude`; MCP continuation accepts prior ledger names as positional arguments. Quick Tasks uses `FIRST_UNISSUED` after checking the index range. End only a known test app by writing its own `done` marker. No account, system setting or live app permission is needed for cleanup.

## Reading the evidence

`measure.py` validates the frozen schedule, rejects duplicate keys across batches and reconciles receipts. `coverage.py` maps the [acceptance plan](../../docs/voice-acceptance.md) to the observed behavior. `report.py` writes the local HTML snapshot and redacted CSV. After the jobs stop writing, `verify.py --pack` reconciles that ledger with each source log and bundles the report and linked proof media. These reports are specific to the 0.6.2 campaign and keep earlier evidence separate. The UI videos use captured offscreen views and generated speech, with the physical microphone replaced by a private driver. A screen recording of an entire personal session is never required.
