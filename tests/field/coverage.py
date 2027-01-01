"""Associate individual acceptance questions with exactly the evidence available here."""
from pathlib import Path
import re,sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from measure import repo,dest,series,score
from collections import Counter

evidence="""
Observed|Fresh offscreen app profiles on Nano and Flash. The host app stayed inactive.
Observed|Both runs waited for the rendered title and clicked the first button.
Observed|After a real WebKit close, a fresh test process read the saved dismissal and skipped the welcome screen.
Partial|A connected agent suppressed welcome in the launch decision. No live client was reconfigured.
Earlier|The earlier waveform runs started with saved connections and no default.
Observed|The Quick Tasks choice led to the provider picker in real WebKit.
Observed|Both access checkboxes were checked on each clean profile.
Partial|Both defaults and three settings links were checked. No OS prompt was approved.
Simulated|The offline worker suite checked access choices across saved models.
Observed|The waveform started the saved connection and the welcome page stayed closed.
Partial|The API preset route ran. No real secret was pasted into the view.
Observed|Empty fields, an invalid address, remote HTTP and an address with a query were rejected before generation.
Observed|Nano used the configured LiteLLM connection, including streamed responses.
Observed|Flash used the configured InferHub connection, including streamed responses.
Partial|The driver chose each provider and received a reply. Upstream model weights are unverifiable here.
Observed|The session test checked account isolation with fresh local stores.
Simulated|Offline callback, signed sample identities and model selection. No real OAuth approval.
Simulated|Refresh and sign-out ran on a simulated connection.
Partial|Codex demo discovery ran. Gemini voice and live registration changes were excluded.
Simulated|Registration tests use temporary config and checks for neighboring entries.
Observed|The real offscreen waveform action entered Live with a generated audio source.
Mixed|The recognizer processed generated speech. Ten original numeric transcripts changed a two-digit number to a three-digit number.
Partial|Real editor submission and clearing ran. No global Return event was injected.
Earlier|Earlier keyboard startup checks counted permission requests in an isolated driver.
Earlier|Earlier denied-microphone simulation checked the keyboard fallback.
Earlier|Earlier missing-default test checked that startup stopped before a mic request.
Observed|Four sample rates in the speech gate exercise.
Observed|Sessions stopped real streams at their first text and checked late events for 180 ms.
Simulated|The Python action test interrupted a mock control sequence.
Observed|A fresh question recovered the saved note after Stop.
Observed|Both API models saw generated visual fixtures.
Partial|The same question ran against both colors. The report retains wrong answers.
Observed|The setup driver varied motion order while asking the same spoken question.
Partial|The screen adapter supplied a synthetic still. No current personal screen was used.
Observed|Ordered H.264 samples were read through a private replay socket.
Partial|The replay bridge tested stored marks. No real user pen was sampled.
Simulated|A missing mark or motion request could not trigger a new screen capture in tests.
Simulated|Worker checks counted zero outbound frames with sharing disabled.
Simulated|A simulated response containing an action from an image produced no proposal.
Simulated|The offline test checked history after the visual response.
Partial|Generated samples entered the production video buffer with voice active.
Partial|The reverse startup order was exercised with generated footage.
Partial|Toolbar and replay lifecycle checks ran separately.
Observed|The typed question succeeded after closing the video buffer with voice active.
Observed|The private replay and native toolbar tests covered pause and resume.
Observed|The replay bridge checked silent output and explicit sample audio.
Partial|Control-state and release checks ran with simulated audio hardware.
Observed|The replay suite decoded clips with and without an audio track.
Partial|Expiry and bounds were tested. No five-minute real desktop recording.
Observed|The replay bridge checked stop, expiration and unavailable content.
Observed|Only the disposable, unique bundle and named test window were eligible for input.
Observed|The receiving app verified Boxes, Units and Calculate.
Observed|Each combination used a typed or speech-derived request.
Observed|The installed worker used real remote providers for named control plans.
Observed|The harness required the exact action list. The new recorded demonstrations also show a rendered review.
Observed|An exact proposal received one approval. Receipts and unresolved outcomes are reported separately.
Observed|Increment pairs were scored against both expected products.
Observed|Swap pairs needed matching products and two full passes.
Earlier|The native keypad fixture exercised eleven presses. No personal Calculator input in this batch.
Partial|Actual input guards were encountered. Stale and ambiguous cases also ran in fixtures.
Simulated|An isolated gate verified access revocation without switching the real Mac off.
Earlier|The native control fixture included duplicate labels.
Partial|A missing window stopped dispatch. Only new cases followed a read-only target check.
Simulated|Reservation expiry and ownership tests ran on separate gates.
Partial|Test windows were inactive on accepted receipts. The observer checked Chrome activation.
Simulated|Protected app tests used synthetic target lists.
Earlier|The native fixture checked protected controls and duplicate targets.
Partial|Only local sample form events were delivered. No messaging site was involved.
Simulated|The earlier screenshot failure with trailing command text has a specific regression test.
Partial|Settings behavior was tested. User-facing copy for every disabled path remains unchecked.
Observed|A new unspecified browser task selected the Agent Chrome transport.
Partial|The disposable tabs retained their identities. No personal browser profile was touched.
Simulated|Paired-tab tests used a local transport fixture.
Observed|Separate task handles were checked on both visibility modes.
Simulated|Pre-dispatch fallback was tested on the bound document.
Simulated|The lost-response test verified one outcome check without replay.
Observed|A trusted change, retained text, enabled button, rendered result and single HTTP receipt were required.
Partial|Earlier replacement checks and changed-document simulations ran. Personal tabs were excluded.
Mixed|Both tab stops under concurrent edits failed. Separate motion-only tests decoded both isolated clips.
Observed|Both tab failures stopped without creating a wider recording.
Observed|A temporary access root checked the master control captions and revocation.
Observed|The offscreen toolbar delivered distinct button callbacks.
Partial|Review and replay states were exercised independently of the real menu bar.
Observed|Marker checks covered freehand curves, clipping, clearing and three fade lengths.
Partial|The toolbar close event ran. A real Mac lock cycle was excluded.
Observed|Each session checked note creation, recall, isolation and deletion.
Observed|Fresh sessions selected a prior chat, restored the answer and deleted the chat.
Observed|The installed store exercised chat, turn, note and scratch limits across 100 temporary profiles.
Partial|The replay timing test checked redaction. No personal logs were exported.
Partial|The local model answered speech and images. No hands-free local interruption test.
Observed|The packaged MCP discovered tools and the isolated Codex sandbox exercised the demo server.
Partial|Target identity and transport loss have tests. Live app switching was excluded.
Partial|The current executable identity was checked. Reauthorization after an OS prompt was excluded.
Observed|The installed app passed strict signature verification. Main executable and helper contain arm64 and x86_64.
Observed|Browser calls used the installed archive. The AppKit sample used copies with a narrow allowlist.
Observed|The report checks the frozen schedule, pair indices, expected actions and resulting products.
Observed|Original blind, sealed and new supplemental sets are shown separately.
Mixed|Both provider demos and the motion-only clips decoded. The earlier concurrent recording failures remain in the report.
Earlier|Install logs show retained settings. No new installation or rollback was attempted.
Observed|Read-only checks verified version, process identity, access and Nano capabilities on this Mac.
""".strip().splitlines()

def generate():
    plan=(repo/'docs/voice-acceptance.md').read_text().splitlines()
    status=evidence.copy()
    for log,items in [('reopen',[3,12]),('capacity',[88])]:
        sample=series(log)
        for i in items:
            if not sample:
                status[i-1]='Open|No evidence in this batch.'
                continue
            label='Mixed' if score(sample)!=len(sample) else ('Observed' if len(sample)==100 else 'Partial')
            status[i-1]=f'{label}|{score(sample)} of {len(sample)} trials passed. '+status[i-1].split('|')[1]
    counts=Counter(item.split('|')[0] for item in status)
    out=['# PointDesk · 100 acceptance checks','',
         'Read this beside [the measured results](Parallel-results.html). Observed means a runtime path was exercised. It does not mean every trial passed. Earlier evidence is kept separate. Partial, mixed, simulated and open items still have live coverage gaps.','',
         ' · '.join(f'{n} {k.lower()}'for k,n in counts.most_common()),'']
    seen=[]
    for line in plan:
        if line.startswith('### '):
            out+=['','## '+line[4:],'','| # | Check | Evidence | Scope |','|---:|---|---|---|']
        match=re.fullmatch(r'(\d+)\. (.*)',line)
        if match:
            n=int(match[1]); seen.append(n)
            out.append(f'| {n} | {match[2]} | {status[n-1]} |')
    assert len(evidence)==100 and seen==list(range(1,101))
    (dest/'Acceptance.md').write_text('\n'.join(out)+'\n')
if __name__=='__main__':generate()
