# PointDesk release exercise

## Product definition (PDD)

Someone starting PointDesk should be able to choose a provider once, speak while recording a demonstration, ask about a change, and see a requested action happen in the intended app. A feature counts as working only at the layer actually observed. A model answer proves neither input delivery nor the resulting state of another app.

## System specification (SDD)

Keep recording and conversation as independent state machines. Starting either never starts the other. Screen sharing is explicit per question, respects the selected connection, and uses bounded local frames. An agent receives no ambient stream. A replay frame can inform an answer but cannot authorize input. Never type into a guessed recipient. For a named workflow, validate both the control list and the resulting plan, require review, revalidate the target, execute once and check the target's own receipt. Verify against a disposable app. Keep the normal master stop, exclusion and cancellation gates. Never send test traffic to personal windows.

## Acceptance plan

Each step names an observable outcome to check. This is a plan, not a pass report. Track successful turns, failed turns, actual provider calls, received native actions and unsupported surfaces separately. Repeat eligible input, provider and visual combinations at least 100 times each. Freeze randomized cases before implementation. Reserve the blind subset for a separate run. Compare equivalent requests, reversed motion, changed inputs, missing/ambiguous controls and denied access. An unsuccessful input is never replayed.

### First launch
1. Launch a clean local profile without activating a personal window.
2. Verify the welcome heading and the first user action.
3. Close the introduction, reopen and check dismissal persists.
4. Check that existing MCP users bypass first run.
5. Reopen with saved models and no default.
6. Choose Quick Tasks from the mode page.
7. Confirm the default Mac control switch.
8. Confirm the default screen question switch and disclosure.
9. Turn both off and check they stay off.
10. Start the selected model and reopen without enrollment.

### Connections
11. Open the compatible API path with no credentials in the view.
12. Check blank endpoints and invalid addresses fail safely.
13. Reach Mistral through the saved LiteLLM connection.
14. Reach DeepSeek through the saved InferHub connection.
15. Select each profile and verify the responding model.
16. Change accounts and check prior context is absent.
17. Exercise ChatGPT callback, cancellation and model selection.
18. Check refresh and sign-out behavior.
19. Exercise Codex and Antigravity registration independently.
20. Reopen an existing client entry without overwriting its settings.

### Voice and keyboard
21. Press the waveform and observe the listening state.
22. Feed generated speech through the on-device recognizer.
23. Type through the real editor and verify Return submits once.
24. Verify typed startup avoids microphone authorization.
25. Simulate missing audio access and keep typing available.
26. Verify a stale account fails before a microphone request.
27. Vary audio rate and validate sample conversion.
28. Interrupt a response and check for late text.
29. Interrupt a long control sequence and count remaining effects.
30. Verify a replacement request succeeds after cancellation.

### Visual context
31. Probe each provider with new synthetic images.
32. Compare colors after changing only the image.
33. Reverse temporal order while keeping the words fixed.
34. Ask about the current display without starting recording.
35. Ask about earlier motion and verify ordered frames arrive.
36. Refer to a faded mark and retrieve its recorded image.
37. Remove history and check that replay does not capture a current screen.
38. Disable sharing and verify no visual data leaves.
39. Reject action proposals made from image content.
40. Check that image responses do not persist as chat history.

### Recording
41. Start screen-only recording during Quick Tasks.
42. Start Quick Tasks while screen recording is active.
43. End Live without discarding video.
44. Stop recording without interrupting conversation.
45. Pause and resume while tracking elapsed time.
46. Verify microphone narration requires explicit selection.
47. Avoid running two microphone owners at once.
48. Export silent and narrated clips and decode real frames.
49. Check the five-minute, memory and export limits.
50. Discard and check that subsequent access fails.

### Native computer use
51. Inspect only the unique disposable window.
52. Match real accessible field names.
53. Check a generated voice instruction and a typed equivalent.
54. Ask a real model for a named action plan.
55. Validate the displayed plan against the request.
56. Press Run once and read the receiving application's event log.
57. Change quantity and require the product to change proportionally.
58. Swap operands and require the product to stay the same.
59. Check keypad entry, addition and rendered output.
60. Stop on an interrupted, ambiguous or stale target.

### Interaction safety
61. Check disabled access cannot issue app commands.
62. Ensure a duplicate label never picks the first match.
63. Recover from missing application and window.
64. Verify input reservations expire and release on failure.
65. Verify no personal task gains or loses focus.
66. Reject a request targeting an excluded app.
67. Detect protected controls and skip sensitive content.
68. Distinguish drafting from sending.
69. Keep malformed action syntax out of the assistant reply.
70. Verify controls-off feedback describes the necessary setting.

### Browsers and scoped recording
71. Select the preferred browser only when unspecified.
72. Preserve requested browser, profile, window and tab.
73. Inspect a paired page before interacting.
74. Confirm background and minimized constraints are retained.
75. Check fallback after a confirmed pre-dispatch failure.
76. Block a repeat after an uncertain write.
77. Check a reactive editor and verify its rendered value.
78. Test tab changes and stale targets.
79. Finalize scoped tab and window video and check leakage.
80. Fail closed on a missing connection or narrower scope.

### Panel, ink and state
81. Verify master Start and Stop presentation.
82. Verify the six floating controls route to distinct actions.
83. Check the displayed timer and review controls.
84. Inspect pen strokes, timer expiration and clearing.
85. Verify hide, reopen and lock cleanup.
86. Create, recall, forget and isolate explicit memory.
87. Start, select, restore and delete chats.
88. Check session and scratch space limits.
89. Verify no private text, microphone data or credentials in diagnostics.
90. Verify local-only assistant availability and interruption handling.

### Release gates
91. Exercise the MCP handshake and tool schemas.
92. Test paired target identity, cancellation and disconnected helper errors.
93. Test Mac permission hints and screen recording identity.
94. Validate the universal build and signed contents.
95. Test the packaged runtime independently of source.
96. Run frozen metamorphic pairs and report differences.
97. Score unseen holdout cases separately from development cases.
98. Capture actual rendered application evidence and check playback.
99. Preserve rollback, user choices and the access state during update.
100. Recheck the running identity, settings and outstanding live-user checks.
