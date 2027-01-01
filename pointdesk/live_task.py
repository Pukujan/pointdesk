"""Private stdio adapter for Quick tasks. Only finalized, local requests dispatch input."""
import contextlib
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from activity import Session
from bridge import Desktop, DeskError, frame_info, require
from live_actions import app_target, execute, key, plan
from mac_transport import MacTransport
import workspace
import replay

CALC = 'com.apple.calculator'
BROWSERS = {'com.brave.Browser', 'com.apple.Safari', 'com.google.Chrome', 'com.microsoft.edgemac',
            'org.mozilla.firefox', 'company.thebrowser.Browser'}
CALC_SUM = re.compile(r"(?:(?:please|can you|could you) )?(?:open |use |launch )?(?:the )?calculator"
                      r"(?: app)?[,. ]+(?:and |then )*(?:(?:add|type|enter|calculate|what is|do) )?"
                      r"([\d,]+)\s*(?:plus|\+)\s*([\d,]+)(?: please)?", re.I)
STOP = {'stop', 'wait', 'cancel', 'cancel that', 'stop that', 'hold on', 'never mind', 'nevermind', 'pause'}
BLOCK = re.compile(r'\b(?:approve|grant access|allow|authorize|send|pay|purchase|buy|delete|remove|'
                   r'confirm|publish|submit|post|transfer|reset|install|sign out|quit|uninstall)\b', re.I)


def interpret(text):
    word = key(text)
    if word in STOP:
        return [{'action': 'stop'}]
    m = CALC_SUM.fullmatch(word)
    if m:
        numbers = [n.replace(',', '') for n in m.groups()]
        require(all(re.fullmatch(r'[0-9]{1,10}', n) for n in numbers), 'Use two whole numbers.')
        return [{'action':'sum', 'numbers':numbers}]
    if re.match(r'^(?:please )?(?:search|find) (?:in )?(?:grade|braid|bray|grave|bravey)\b', word):
        raise DeskError('I’m unsure which browser you meant. Please type the browser name.')
    if word.startswith('show me ') and word not in ('show me brave', 'show me brave browser', 'show me calculator'):
        return []
    if word.startswith(('show ', 'bring ')) and not re.search(r'\b(?:app|front|foreground|up|me)\b',word):
        return []
    if word.startswith('type '):
        return [{'action':'type','text':text.strip()[5:]}]
    actions = plan(text)
    require(len(actions)<=6, 'Ask for up to six actions at a time.')
    for step in actions:
        if step['action']=='app':
            require(not re.search(r'\b(?:and|then|with|before|after|into|in|for|to)\b', step['name']),
                    'I couldn’t isolate the app name. Nothing was opened.')
        if step['action']=='click' and BLOCK.search(step.get('label','')):
            raise DeskError('Complete that sensitive click yourself.')
    return actions


class Interrupt:
    def __init__(self):
        self.stopped = False
        self.ready = threading.Event()
        self.ready.set()

    def cancel(self):
        self.stopped = True
        self.ready.set()

    def check(self):
        require(self.ready.wait(35) and not self.stopped, 'Interrupted. Check any action already in progress.')


def calculate(desk, step, check):
    a,b = step['numbers']
    labels = [*a, 'Add', *b, 'Equals']
    window = None
    for index, label in enumerate(labels):
        check()
        args = dict(action='press_sequence', app=CALC, labels=[label])
        if index == 0:
            args['open_first'] = True
        else:
            args['window'] = window
        result = json.loads(workspace.perform(desk,args)[0]['text'])
        require(result.get('pressed')==1 and result.get('window') and (not window or window==result['window']),
                'Could not confirm Calculator input. Check the display.')
        window = result['window']
    return f'Pressed {len(labels)} buttons. The expected sum is {int(a)+int(b):,}. Check the display.'



# Named background workflows never borrow the active app or send global keys.
# "In one sentence, what ..." is a question, not a window selector.
NAMED = re.compile(
    r"^(?:please )?in ([\w +.-]{1,55}?)(?:[,.:]\s*|\s+)"
    r"((?:please\s+)?(?:set|press|click|fill(?:ed)?|enter|put|make|create|build|add|update|choose|change|select|use)\b.+)$",
    re.I)
PRIVATE = re.compile(r'\b(?:password|passcode|pin|api key|token|card number|secret|login|log in)\b', re.I)


def named_controls(desk, target):
    rows=json.loads(workspace.inspect(desk,dict(action='controls',**target))[0]['text'])
    require(not rows.get('truncated'), 'This window is too complex for a reliable background task.')
    return [c for c in rows['controls'] if c['role'] in ('field','button') and 0<len(c['label'])<=72
            and not PRIVATE.search(c['label']) and not BLOCK.search(c['label'])]


def prepare(desk, name, prompt, check):
    require(desk.workspace, 'Mac actions are off. Enable them in Quick tasks setup.')
    require(not PRIVATE.search(prompt),'Keep secrets out of voice commands.')
    app=app_target(desk, key(name))
    require(app['running'], 'Open that app first. I’ll leave it in the background.')
    require(app['app'] not in BROWSERS, 'Use an agent with a verified tab connection for background browser tasks.')
    windows=json.loads(workspace.inspect(desk,dict(action='windows',app=app['app']))[0]['text'])['windows']
    require(len(windows)==1,'I need exactly one matching window. No input sent.')
    target=dict(app=app['app'],window=windows[0]['id'])
    controls=named_controls(desk,target)
    require(controls and len(controls)<=64, 'No unambiguous set of controls available.')
    check()
    return dict(target=target, controls=controls, name=app['name'], prompt=prompt)


def validate_steps(available, steps):
    require(isinstance(steps,list) and 1<=len(steps)<=24,'Use between 1 and 24 named actions.')
    plan=[]
    for row in steps:
        require(isinstance(row,list) and len(row) in (2,3) and all(isinstance(v,str) for v in row),
                'The model returned an invalid action. Nothing sent.')
        kind, label = row[:2]
        require((kind=='press' and len(row)==2) or (kind=='set' and len(row)==3),
                'Unexpected control operation.')
        role='field' if kind=='set' else 'button'
        matches=[c for c in available if c['role']==role and c['label'].casefold()==label.casefold()]
        require(len(matches)==1, 'A control was missing or ambiguous. Nothing sent.')
        action=dict(action='press' if kind=='press' else 'set_text',label=matches[0]['label'],role=role)
        if kind=='set':
            from bridge import single_line
            action['text']=single_line(row[2],160)
        plan.append(action)
    return plan


def workflow(desk, request, check, progress):
    target=request['target']
    check()
    actions=validate_steps(named_controls(desk,target), request['steps'])
    for n,action in enumerate(actions):
        check()
        try:
            workspace.perform(desk,dict(**target,**action))
        except DeskError as error:
            raise DeskError(f'Stopped after {n} of {len(actions)} controls. {error}') from error
        progress(n+1,len(actions),action['label'])
    return {'answer':f'The app accepted {len(actions)} actions. Check the result in its window.', 'input':True}



def process(desk, req, interrupt, progress=lambda *a:None):
    def check():
        interrupt.check()
        desk.gate.check_enabled()
    check()
    text = req['text'].strip()
    if req.get('op') in ('motion', 'mark'):
        query = dict(mode=req['op'])
        if req['op']=='motion':
            length=re.search(r'\blast (\d+) seconds?\b',text,re.I)
            query.update(seconds=min(30,max(1,int(length[1]))) if length else 5,count=4)
        items=replay.read(desk,query)
        meta=json.loads(items[0]['text'])
        require(meta.get('state')!='off' and len(items)>1,
                'No recorded moment is available. Start the red recording button before the demonstration.')
        check()
        return dict(frames=[item['data'] for item in items[1:]],times=meta['times'])
    if req.get('op')=='screen':
        capture = desk.live('capture',{'op':'capture'})
        frame_info(capture)
        require(capture['app'].casefold() not in desk.excluded, 'That app is excluded.')
        check()
        return {'image':capture['data']}
    if req.get('op')=='workflow':
        return workflow(desk,req,check,progress)
    task=NAMED.fullmatch(text)
    if task:
        return prepare(desk,task[1],task[2],check)
    if re.search(r"\b(?:type|write|put|send|tell)\s+(?:it|that|this|him|her|them)\b",text,re.I) and not re.match(r'^type ["“]',text,re.I):
        raise DeskError('Name the app, the field and the exact draft. Nothing was typed or sent.')
    steps = interpret(text)
    if not steps:
        return {'ask':True}
    if steps[0]['action']=='stop':
        return {'answer':'Stopped.'}
    require(desk.workspace, 'Controls are off. Enable Mac actions in Quick tasks setup.')
    check()
    desk.gate.check()
    if steps[0]['action']=='sum':
        return {'answer':calculate(desk, steps[0], check)}
    needs_target = lambda step: step['action'] not in ('app','search')
    anchor = None
    if any(map(needs_target,steps)):
        require(all(map(needs_target,steps)), 'Open the app first, then give the next command.')
        anchor = frame_info(desk.live('capture', {'op':'capture'}))
        require(req.get('app') == anchor['app'], 'The active app changed. No input sent.')
        if any(s.get('key')=='new_tab' for s in steps):
            require(anchor['app'] in BROWSERS, 'Focus the intended browser first.')
        if any(s['action']=='key' and s['key']=='enter' for s in steps):
            require(len(steps)==1, 'Press Return separately after checking your input.')
    elif len(steps)>1:
        raise DeskError('Open one app at a time.')
    if steps[0]['action']=='app':
        target=app_target(desk,steps[0]['name'])
        check()
        request = dict(action='activate', app=target['app'])
        if not target['running']:
            request.update(action='launch',background=False)
        outcome=json.loads(workspace.perform(desk,request)[0]['text'])
        require(outcome.get('front') and outcome.get('app')==target['app'],
                'I couldn’t confirm the app was in front. Check before trying again.')
        return {'answer':target['name']+' is in front.'}
    outcome = execute(desk, steps, check, initial=anchor, pin=True)
    if anchor:
        outcome += ' The app’s response is unverified.'
    return {'answer':outcome, 'input':any(s['action'] in ('type','search') for s in steps)}


def run(control, excluded):
    desk = Desktop(workspace=control, exclude=excluded)
    desk.gate.check_enabled()
    desk.session = Session(desk.gate.root, {'name':'PointDesk Quick tasks'}, 'live')
    current = None
    active = threading.local()
    with contextlib.closing(MacTransport()) as helper, ThreadPoolExecutor(max_workers=1) as executor:
        def invoke(payload):
            active.token.check()
            desk.gate.check_enabled()
            return helper(dict(payload,live=True))
        desk.invoke = invoke

        def handle(req, token):
            active.token = token
            try:
                def progress(n,total,label):
                    print(json.dumps(dict(progress=True,id=req['id'],text=f"{n} of {total} · {label}")),flush=True)
                result = process(desk,req,token,progress)
            except DeskError as error:
                result = {'error':str(error)}
            except Exception:
                result = {'error':'Could not verify this request. Check the app before repeating it.'}
            finally:
                with contextlib.suppress(DeskError):
                    desk.release()
            print(json.dumps(dict(result,id=req['id'])), flush=True)

        try:
            for line in sys.stdin:
                req = json.loads(line)
                if req['op'] in ('cancel','hold','resume'):
                    if current and req['id']==current[0]:
                        token=current[1]
                        if req['op']=='cancel':
                            token.cancel()
                        elif req['op']=='hold':
                            token.ready.clear()
                        else:
                            token.ready.set()
                    continue
                if current:
                    current[1].cancel()
                current = (req['id'],Interrupt())
                executor.submit(handle, req, current[1])
        finally:
            if current:
                current[1].cancel()
            executor.shutdown()
            desk.session.close()
