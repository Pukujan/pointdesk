"""Produce a self-contained local field report with a redacted CSV and adjacent proof media."""
from pathlib import Path
from html import escape as esc
from collections import Counter,defaultdict
import sys,datetime,os,re,json,shutil
sys.path.insert(0,str(Path(__file__).resolve().parent))
from measure import (base,repo,runs,dest,data,save_csv,keys,names,series,read,reason,score,ok,total_ms)
def rate(n,m):
    return f'{100*n/m:.1f}%' if m else '–'
def count(rows):
    return f'{score(rows):,} / {len(rows):,}' if rows else '–'
def vals(rows,**k):
    return [r for r in rows if all(r[key]==v for key,v in k.items())]
def mean(rows):
    return rate(score(rows),len(rows))
def table(labels,rows):
    return '<div class="grid"><table><thead><tr>'+''.join('<th>'+esc(str(v))+'</th>' for v in labels)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(str(c))+'</td>' for c in row)+'</tr>' for row in rows)+'</tbody></table></div>'
def section(title,words=''):
    return '<h2>'+esc(title)+'</h2>'+('<p>'+esc(words)+'</p>' if words else '')
def card(title,n,description):
    return f'<article><label>{esc(title)}</label><b>{esc(str(n))}</b><small>{esc(description)}</small></article>'
def link(file,label):
    if not (dest/file).is_file():return ''
    return f'<a href="{esc(file)}">{esc(label)}</a>'
def caption(x):return '<p class="note">'+esc(x)+'</p>'

def build():
    d=data()
    quick=d['quick']; pairs=d['pairs']; setup=d['setup']; chats=d['sessions']; cases=d['cases']
    lfm=d['lfm']; new=d['new']; prior=d['prior']; forms=d['forms']; plans=d['plans']
    components=d['controls']; node=series('offline-node'); codex=series('offline-codex')
    asr=d['asr']; capacity=series('capacity'); reopen=series('reopen'); phrasing=d['phrasing']; bridge=series('bridge')
    dest.mkdir(parents=True,exist_ok=True)
    save_csv(quick+setup+chats+lfm+new+prior+forms+node+codex+asr+capacity+reopen+phrasing+bridge+[r for group in components.values() for r in group])
    completed=len(quick)==1696 and len(phrasing)==len(setup)==len(chats)==200 and len(forms)==560 and len(new)==318 and len(asr)==146 and all(len(g)==100 for g in [*components.values(),codex,node,capacity,reopen,bridge])
    now=datetime.datetime.now().astimezone().strftime('%b %d, %Y · %I:%M %p %Z')
    verified=sum(r['verified'] for r in quick)
    reasons=Counter(map(reason,quick)); reasons.pop('pass',None)
    body=f'<header><label>POINTDESK &nbsp; / &nbsp; MAC &nbsp; 0.6.2</label><span>{esc(now)}</span><h1>Can I trust a voice task?</h1><p>Parallel field trials · {"Recorded results" if completed else "Progress snapshot"}</p></header>'
    body+='<div class="cards">'
    body+=card('Quick Tasks',count(quick),f'{mean(quick)} passed both the task and any visual checks')
    body+=card('Mac receipts',f'{verified:,}',f'{verified-score(quick)} successful actions had a wrong visual answer')
    body+=card('First use',count(setup),'New API profile through spoken motion and typed follow-up')
    body+=card('Interrupt & recall',count(chats),'Cancellation after a real reply started, then saved memory')
    body+='</div>'
    body+='<p class="links">'+' '.join([link('Parallel-Nano.mp4','Watch Nano'),link('Parallel-Flash.mp4','Watch Flash'),link('Parallel-trials.csv','Trial ledger · CSV'),link('Acceptance.md','100 checks · evidence map')])+'</p>'
    body+=caption('Real provider calls and real Mac app receipts. The test supplied generated speech and visuals to private test profiles. The installed menu app stayed on. OAuth and a physical microphone were outside this run.')
    body+=section('What failed','A correct action needs the right request, an approved plan and a receipt from the intended app. A wrong visual answer fails the full trial even when the app recorded the right product.')
    body+=table(['Quick Tasks','Trials'],[(k.capitalize(),v)for k,v in reasons.most_common()])
    bad=d['voice_problems']
    body+=caption(f'{len(bad)} plans matched the wrong numbers in {len(set(bad))} speech transcripts. A generated request for 88 became 288. Reusing an utterance across both providers and four visual conditions multiplies one recognition error. The fixture blocked incorrect plans before input. A failed or uncertain input was never resubmitted.')
    body+=caption('In the cases labeled interrupted after generation, the model had finished responding. The test driver stopped work after losing the target. The app surfaced a connection error. Those results do not establish a provider outage.')
    if asr:
        body+=section('Does an alternate transcript help?','A second on-device pass used the same generated audio plus 40 new numeric controls. A match requires both numbers in order. No candidate was used to issue an action.')
        body+=table(['Speech set','First choice','Correct choice available','Multiple number readings'],[
            (label,count(g),sum(r['possible']for r in g),sum(r['ambiguous']for r in g)) for k,label in [
                ('original','Original audio'),('two-digit','80 to 89'),('three-digit','280 to 289')]for g in [vals(asr,kind=k)]])
        misses=[r for r in asr if r.get('first',r['goal'])!=r['goal']]
        body+=caption(f"The intended numbers appeared among the alternatives for {sum(r['possible'] for r in misses)} of {len(misses)} original errors. Simply picking the first result fixed {score(misses)} of them. In the contrast test the recognizer also heard genuine three-digit numbers correctly, so discarding a leading 2 would corrupt valid input.")
    if d['gaps']:
        body+=caption('Receipt numbers missing from completed Quick Tasks — '+', '.join(map(str,d['gaps']))+'. An action may have reached the test app around a timeout. Each unconfirmed request remains a failure.')
    if phrasing:
        body+=section('Same numbers, different wording','Each pair used the same voice, speaking rate, field order and numbers. This exercise stopped at on-device transcription. No action followed.')
        body+=table(['Spoken phrase','80 to 89','280 to 289','Both numbers correct'],[(name,count(vals(g,part='two')),count(vals(g,part='three')),count(g))for kind,name in [('set','Set Boxes to …'),('fill','Fill Boxes with …')]for g in [vals(phrasing,kind=kind)]])
        changed=[(a,b) for a,b in zip(phrasing[::2],phrasing[1::2]) if not ok(a) and ok(b)]
        if len(phrasing)==200 and changed:
            higher=sum(sum(a['heard'])-sum(a['goal'])==200 for a,b in changed)
            body+=caption(f"Changing “set … to” to “fill … with” recovered {len(changed)} requests. In {higher} of those cases, the original reading added 200. These are controlled recordings with one generated voice. The error rate for a person speaking into a microphone is unknown.")
        demo=next(iter(changed),None)
        if demo:
            body+=caption('Hear a matched pair. The clips are the original generated inputs. The numbers beside each clip are the Mac transcript.')
            for r in demo:
                i=r['index']
                filename='Parallel-voice-'+r['kind']+'.wav'
                if not (dest/filename).exists():shutil.copyfile(runs/'paired-speech'/str(i//10*10)/(str(i)+'.wav'),dest/filename)
                body+='<p>'+esc(r['text'])+'<br><b>Heard '+esc(' and '.join(map(str,r['heard'])))+'</b><audio controls preload="none" src="'+filename+'"></audio></p>'
    body+=section('Two providers, sixteen paths','Each path has 106 scheduled trials. Speech here uses prerecorded Samantha utterances, decoded once per request on the Mac and reused across paths. The fresh-profile runs below exercise the audio pipeline again on each run.')
    rows=[]
    for model in keys:
        for how in ['typed','voice']:
            for view,label in [('none','Action only'),('screen','Still'),('mark','Circle'),('motion','Motion')]:
                group=vals(quick,preset=model,input=how,view=view)
                rows.append((names[model],how.title(),label,len(group),sum(r.get('verified',False)for r in group),score(group),mean(group)))
    body+=table(['Model','Input','Visual','Tried','Receipt','Full pass','Rate'],rows)
    body+=table(['Input','Full pass','Rate','Confirmed actions'],[(label,count(g),mean(g),sum(r['actions'] for r in g if r.get('verified'))) for kind,label in [('typed','Keyboard'),('voice','Transcribed speech')] for g in [vals(quick,input=kind)]])
    body+=caption(f"{sum(r['completed'] for r in quick):,} completed provider generations out of {sum(r['calls'] for r in quick):,} started in Quick Tasks. One task can require two calls. The harness used the installed Live worker and Mac helper with an allowlist for a single disposable AppKit form. It supplied synthetic stills, pen images or four frames, then approved exact test plans. It never sampled a personal display.")
    body+=section('Changed inputs, same rule','Each pair flips the color or motion order and either swaps the operands or increments the first by one. A pair passes only if both trials pass and the product follows the expected relation.')
    body+=table(['Pair','Full pairs passed','Rate'],[(label,count(group),mean(group)) for key,label in [('swap','Swap operands · same result'),('increment','Increase Boxes · add one set of Units')] for group in [vals(pairs,relation=key)]])
    body+=caption('These additional cases were frozen before this run. The earlier blind set and a separate sealed set are listed below. Once a set is analyzed it is no longer an unseen holdout.')
    body+=section('Onboarding, recording and interruption','New profiles used the real offscreen setup pages and Live controls with generated PCM and a private video buffer. The tests switched which started first, voice or video, checked the color order, then sent a typed math problem before ending Live.')
    body+=table(['Provider','Setup + voice','Correct order','Typed follow-up','Stop + recall'],[(names[k],count(group),sum(r.get('ordered',False)for r in group),sum(r.get('typed',False)for r in group),count(vals(chats,preset=k)))for k in keys for group in [vals(setup,preset=k)]])
    body+=caption('Interruption used a Stop command at the first streamed text. Each session checked for stale text, recalled a unique note, reopened a chat, checked account isolation and deleted test memory. This does not test physical microphone interruption or continuous video streaming.')
    body+=section('Browser controls','Each browser plan names a local editable field, sample code and button. Each dispatched form needs a retained edit, an enabled button, a new visible receipt and exactly one matching loopback submission. Background and minimized tasks used separate regular Agent Chrome targets through PointDesk.')
    ways=['Replace the field, then click','Click after entering the value','Put the value in the field, then choose','New cases with quoted names and value']
    rows=[]
    for i,way in enumerate(ways):
        g=[r for r in plans if (3 if r['index']>=400 else r['index']//4%3)==i]
        n=sum(r['planned'] for r in g)
        rows.append((way,f'{n} / {len(g)}',rate(n,len(g))))
    body+=table(['Phrasing','Correct plans','Rate'],rows)
    body+=caption('Of 132 requests using “Put … in Draft. Choose Store sample.”, 27 produced exact plans, 103 returned a different plan and two had no provider reply. The two other original phrasings produced 268 exact plans in 268 requests.')
    body+=table(['Test set','Plans assessed','Accepted plans','Verified in the browser','Success after acceptance'],[
        (name,len(all_plans),sum(r['planned']for r in all_plans),count(sample),count([r for r in sample if r['planned']]))
        for name,quoted in [('Original requests',False),('Quoted names and codes',True)]
        for all_plans in [[r for r in plans if (r['index']>=400)==quoted]]
        for sample in [[r for r in forms if (r['index']>=400)==quoted]]])
    rows=[]
    for k in keys:
        for mode in ['background','minimized']:
            g=vals(forms,preset=k,mode=mode)
            rows.append((names[k],mode.title(),len(g),sum(not r['planned'] for r in g),sum(bool(r.get('actions')) for r in g),score(g)))
    body+=table(['Model','Visibility','Logged','Rejected plans','Input observed','Receipts'],rows)
    approved=[r for r in forms if r['planned']]
    body+=caption(f'Full path including the planning step · {count(forms)}. Approved plan through verified form submission · {count(approved)}. One submitted sample had to produce exactly one matching local receipt.')
    body+=caption(f"The test planner received {sum(bool(r.get('received')) for r in plans)} replies in {len(plans)} calls. The browser interactions used the installed MCP connection. Quoted cases are a separate follow-up with different codes. No personal site or message was used.")
    failed=Counter(reason(r) for r in forms if r['planned'] and not ok(r))
    body+=table(['Accepted plan without a verified receipt','Count'],[(k.capitalize(),v) for k,v in failed.most_common()])
    body+=caption('The first activation happened while two isolated tests were in progress. Both stopped after editing their local fields. Chrome became active again during another batch. Its minimized page received one local submission before the guard stopped the test. The observer could not determine what caused the activations. No button press was repeated. Uninterrupted background use remains unverified.')
    body+=section('Local LFM3 and the MCP adapter','The local model answered independently. A strict adapter mapped valid numbers or colors to a separate AppKit window, filled two fields and pressed Calculate. It checked the result in that window. The adapter chose the actions in this exercise.')
    body+=table(['Local input','Model check','Delivered + confirmed','Invalid output'],[(k.title(),count(vals(lfm,mode=k)),count(group),sum(reason(r)=='model answer mismatch' for r in group)) for k in ['typed','voice','visual']for group in [vals(new,mode=k)]])
    body+=caption('The model-only check looks for the expected numbers or color. Delivery requires an exact parsed answer. '+count(prior)+' previously generated answers also passed new MCP delivery attempts. These older answers are excluded from fresh model calls.')
    body+=section('What parallel execution cost')
    body+=caption('Speech recognition, model calls, memory tests and the two browser sessions could overlap. Input into a shared Mac waited in a queue to prevent a field or button from receiving another task’s action. Queue time is part of this stress test.')
    intervals=d['intervals']
    body+=table(['Timing','Median','95th percentile'],[(label,f'{a:.2f} s',f'{b:.2f} s') for label,group,k in [('Quick Task, including model and queue',quick,'ms'),('Time waiting for Mac input',quick,'queueMs'),('Native action through receipt',[dict(duration=r['writeEnd']-r['writeStart'])for r in quick if r.get('writeEnd')],'duration'),('New profile through end of Live',[dict(duration=r['ended']-r['started']) for r in setup],'duration')] for a,b in [total_ms(group,k)]])
    body+=caption(f"{len(intervals):,} measured input intervals, {d['overlaps']} overlaps. {d['incomplete']} intervals had no recorded finish. Requests waited behind other tests. These timings are for a stressed test machine and exclude the wait before a conversational request arrives.")
    body+=section('Separate component checks','These are repeated offscreen exercises or offline simulations. They do not add to the number of verified model-driven tasks.')
    labels={'access':'Master switch and session status','pill':'Floating toolbar and Live controls','marker':'Drawing, fades and clipping','speech':'Speech gate at four sample rates','setup':'Setup, sample connections and saved models'}
    body+=table(['Exercise','Passed'],[(labels[k],count(v))for k,v in components.items()]+[('Offline sign-in and worker suite · 11 checks per run',count(node)),('Cold Codex MCP discovery · demo sandbox',count(codex)),('Saved history, note limits and temporary scratch space',count(capacity)),('Welcome dismissal, invalid endpoints and a fresh process',count(reopen)),('MCP replay, clip export and redacted diagnostics',count(bridge))])
    body+=caption('Each storage run filled 51 chats, checked the 50-turn history and six recent turns, hit the 30-note limit, simulated eight cancellations, then checked that the last four temporary entries cleared on reopening. The separate setup exercise used disposable app preferences and checked that blank and invalid endpoints never reached model generation.')
    body+=caption('105 Python checks and 11 Node checks passed in the initial regression run. The replay bridge also passed audio opt-in, mark retrieval, clip decoding, expiry and stop checks.')
    body+=section('Earlier attempts kept separate')
    body+=table(['Earlier batch','Passes','Confirmed results'],[(label,count(g),sum(r['verified'] for r in g)) for k,label in [('nativeDev','Initial actions'),('visualsDev','Initial visual tasks'),('supplement','Supplement'),('holdout','Original blind set'),('sealed','Sealed set')] for g in [read(k)]])
    body+=caption('The original blind run could not find its test window. It scored zero full passes. The new set used different stimuli and fresh windows, so its score cannot prove that every earlier failure was fixed.')
    body+=section('Evidence and remaining gaps','Both tab recordings failed at finalization while edits were running under load. PointDesk reported it could no longer verify the tab connection. No file was saved and capture did not widen. A later motion-only run decoded 12 and 13 frames in two silent clips. Each showed motion in its assigned color without the other tab’s color. The observer saw no Chrome activation during that run.')
    body+='<div class="gallery">'
    for file,label in [('Parallel-Nano-result.jpg','Nano · Live and the result in Dispatch Studio'),('Parallel-Flash-result.jpg','Flash · Live and the result in Dispatch Studio'),('Parallel-1000.png','Quick Task · receiving app'),('Parallel-MCP-100.png','MCP · receiving app')]:
        if (dest/file).exists():body+=f'<figure><a href="{file}"><img src="{file}" alt="{label}"></a><figcaption>{label}</figcaption></figure>'
    body+='</div>'
    for group in [[('Parallel-Nano.mp4','New Nano demo'),('Parallel-Flash.mp4','New Flash demo'),('Parallel-tab-green.mp4','New background tab'),('Parallel-tab-pink.mp4','New minimized tab')],[('Installed-nano.mp4','Earlier Nano run'),('Installed-flash.mp4','Earlier Flash run'),('ScreenCaptureKit.mp4','Earlier isolated window run')],[('Earlier-'+x+'-'+y+'.mp4','Earlier '+x+' · '+y) for x in ('tab','window') for y in ('green','pink')]]:
        body+='<p class="links">'+' '.join(link(f,l) for f,l in group)+'</p>'
    if all((dest/('Parallel-'+m+'.mp4')).exists() for m in ['Nano','Flash']):
        body+=caption('The two new videos show rendered offscreen views from fresh test profiles using the installed resources, generated speech and a real background receipt. Both demonstrations produced 26 × 13 = 338. The longest gaps between captured UI frames were 1.39 seconds for Nano and 3.07 seconds for Flash. The export holds the last frame during each gap.')
    body+=caption('Live OAuth, an actual Gemini or ChatGPT voice turn, a physical microphone, real permission dialogs, selected personal browser tabs and personal messages remain outside these tests. The installed app version and its MCP version are separate. This run used app 0.6.2 with a helper reporting 0.6.0.')
    template=Path(__file__).with_name('report.html').read_text()
    tmp=dest/'Parallel-results.tmp'
    tmp.write_text(template.replace('<!-- body -->',body))
    tmp.replace(dest/'Parallel-results.html')
    print('Quick',score(quick),len(quick),'setup',count(setup),'chat',count(chats),'fresh MCP',count(new),'browser',count(forms),'snapshot complete',completed)

if __name__=='__main__':
    assert __debug__
    build()
