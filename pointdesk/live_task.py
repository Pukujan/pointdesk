"""Quick Tasks desktop adapter. Takes provider tool calls, never speech or model prose."""
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from activity import Session
from bridge import Desktop, DeskError, frame_info, require
from live_actions import AppLookupError, app_target, key
from mac_transport import MacTransport
import clips
import replay
import web
import workspace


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


def result(parts):
    return json.loads(parts[0]['text'])


def app_named(desk, name):
    require(isinstance(name, str) and name.strip(), 'Which Mac app?')
    return app_target(desk, key(name))


class WindowLookupError(DeskError):
    """Window selection was needed before any action could be taken."""


def resolve(desk, args, check):
    app = app_named(desk, args['app'])
    target = dict(app=app['app'])
    if args.get('window'):
        target['window'] = args['window']
    else:
        check()
        windows = result(workspace.inspect(desk, dict(action='windows', **target)))['windows']
        if len(windows) != 1:
            raise WindowLookupError('Inspect windows for that app and choose the intended window.')
        target['window'] = windows[0]['id']
    return target


def workspace_call(desk, op, args, check, progress):
    if op == 'open_app':
        app = app_named(desk, args.get('app'))
        check()
        action = dict(action='launch', app=app['app'], background=args.get('background', False))
        out = result(workspace.perform(desk, action))
        return dict(out, app=app['app'], name=app['name'])
    if op == 'controls':
        target = resolve(desk, args, check)
        if 'labels' in args:
            require('steps' not in args, 'Use either labels or steps.')
            check()
            reply = result(workspace.perform(desk, dict(target,action='press_sequence',labels=args['labels'])))
            return dict(reply,app=target['app'],window=target['window'])
        steps = args.get('steps')
        require(isinstance(steps, list) and steps, 'Name the controls to operate.')
        requests = []
        for step in steps:
            require(isinstance(step, dict) and step.get('action') in ('press', 'set_text')
                    and step.keys() <= {'action', 'role', 'label', 'text', 'scope'}, 'Invalid control operation.')
            request = dict(step, **target)
            workspace.plan(desk, request, change=True)
            requests.append(request)
        receipts = []
        for index, action in enumerate(requests):
            check()
            try:
                parts = workspace.perform(desk, action)
                receipts.append(dict(action=action['action'], label=action['label'], result=result(parts)))
            except DeskError as error:
                raise DeskError(f'{index} of {len(requests)} confirmed. {error}') from error
            progress(index+1, len(requests), action['label'])
        return dict(accepted=len(steps), app=target['app'], window=target['window'], receipts=receipts)
    options = args.copy()
    action = options.get('action')
    if op == 'window':
        require(action in ('minimize','restore','close','activate','quit','open_extensions','enter'), 'Invalid window action.')
    if action == 'list':
        if 'app' in options:
            options['query'] = options.pop('app')
    elif action in ('controls', 'minimize', 'restore', 'close', 'extensions', 'open_extensions', 'enter'):
        options.update(resolve(desk, options, check))
    else:
        options['app'] = app_named(desk, args.get('app'))['app']
    check()
    return result((workspace.inspect if op == 'inspect' else workspace.perform)(desk, options))


def inspect_view(desk, args, check):
    mode = args.get('mode')
    require(mode in ('screen', 'mark', 'motion'), 'Choose a current screen, mark, or motion.')
    if mode == 'screen':
        status = desk.live('inspect', {'op':'status'})
        if status['capture']:
            capture = desk.live('capture', {'op':'capture'})
            info = frame_info(capture)
            # A display read does not require permission to send input.
            require(info['app'].casefold() not in desk.excluded, 'That app is excluded.')
            check()
            desk.last_frame = info if desk.workspace else None
            return dict(image=capture['data'], width=info['width'], height=info['height'], app=info['app'])
        # A user-selected recording can be shared even if the helper lacks
        # an independent display grant. Historical frames never target input.
        require(not desk.excluded and result(replay.read(desk, {'mode':'status'})).get('state')=='recording',
                'For screen questions start Record or allow Screen Recording for the capture helper.')
        mode = 'still'
    desk.last_frame = None
    query = dict(mode=mode)
    if mode == 'motion':
        query.update(seconds=args.get('seconds',5),count=args.get('count',4))
        query.update({k:args[k] for k in ('anchor','ago','end','back') if k in args})
    elif mode == 'mark' and 'back' in args:
        query['back'] = args['back']
    items = replay.read(desk, query)
    meta = result(items)
    require(meta.get('state')!='off' and len(items)>1, 'No recorded moment is available.')
    check()
    return dict(frames=[item['data'] for item in items[1:]], times=meta['times'], historical=True)


def pointer(desk, args, app, check):
    require(args.get('action') in ('click','scroll'), 'Invalid pointer operation.')
    old = getattr(desk,'last_frame',None)
    if 'x' in args or 'y' in args:
        require(old, 'Take a current screen view before pointing at coordinates.')
    view = desk.snapshot({'mode':'current','for_action':True})
    try:
        frame = desk.pending[1]
        require(app == frame['app'], 'The active app changed. No input sent.')
        if old and ('x' in args or 'y' in args):
            require(all(frame[k] == old[k] for k in ('display','app','target','width','height')),
                    'The target window changed. No input sent.')
        request = dict(args, frame_id=result(view)['frame_id'])
        label = request.pop('label',None)
        if label:
            match = desk.live('inspect',dict(frame,op='locate',jpeg=view[1]['data'],label=label))
            request.update(x=match['x'], y=match['y'])
        check()
        desk.action(request)
        return dict(input_sent=True)
    finally:
        desk.last_frame=None
        desk.release()


def system_input(desk, op, args, app, check):
    # A fixed, typed entry point in the signed menu app. No command text,
    # shell expansion, pasted scripts, or display permission required.
    binary = Path(sys.argv[0]).resolve().parent.parent / 'MacOS' / 'PointDesk'
    require(binary.is_file(), 'Start Live in the installed PointDesk app.')
    target = args.get('browser') if op=='open_url' else args.get('app')
    target = app_named(desk,target)['app'] if target else (app if op=='keyboard' else None)
    if op=='open_url':
        steps = [dict(url=web.address(args.get('url')))]
    else:
        require(target and target==app and desk.allows(target),'The foreground app changed. No keys sent.')
        steps = args.get('steps')
        require(isinstance(steps,list) and steps and all(isinstance(s,dict) and set(s) in ({'key'},{'text'})
                and isinstance(next(iter(s.values())),str) for s in steps),'Invalid keyboard events.')
    with desk.gate.locked() as lock:
        desk.gate.check()
        require(not desk.gate.read(lock),'Another agent reserved input.')
        with desk.session.record('control'):
            for step in steps:
                check()
                try:
                    p = subprocess.run([str(binary),'--quick-input'],input=json.dumps(dict(step,app=target)),
                                       text=True,timeout=10,capture_output=True)
                    receipt = json.loads(p.stdout)
                except (subprocess.SubprocessError,OSError,ValueError) as error:
                    raise DeskError('Could not confirm the Mac input. Check the target before continuing.') from error
                require(receipt.get('ok'),receipt.get('error','Could not verify input.'))
    return dict(receipt,accepted=len(steps))


def browser_call(desk, args, check):
    params = args.copy()
    # Providers sometimes echo the browser and mode from the tool result.
    # Accept that only when the task is still bound to those exact values.
    if 'target' in params and params.get('action') != 'open':
        target = desk.router.select(params)
        for key in ('browser','mode','window'):
            if key in params:
                require(params.pop(key) == getattr(target,key),
                        'Browser target and selection disagree. No action taken.')
    if params.get('action') in ('press','set_text','enter'):
        require('target' in params, 'Inspect the page to get the intended browser target.')
        if not target.ticket or target.expires <= time.monotonic() or (params.get('role','button' if params['action']=='press' else 'textbox'),
                                 params.get('label')) not in target.choices:
            target.inspect({k:params[k] for k in ('label','role') if k in params})
        params['ticket'] = target.ticket
    check()
    output = result(desk.router.run(params))
    output.pop('ticket', None)
    return output


def process(desk, req, interrupt, progress=lambda *a:None):
    def check():
        interrupt.check()
        desk.gate.check_enabled()
    check()
    op, args = req.get('op'), req.get('args',{})
    require(isinstance(args,dict),'Invalid tool arguments.')
    args = {k:v for k,v in args.items() if v is not None}
    if op in ('motion','screen','mark'):
        return inspect_view(desk, dict(args,mode=op), check)
    require(desk.workspace, 'Mac actions are off for this connection.')
    if op == 'target_view':
        desk.last_frame = None
        if 'app' in args and 'target' not in args:
            args.update(resolve(desk,args,check))
        items = clips.observe(desk, desk.router, args, check)
        return dict(result(items),frames=[item['data'] for item in items[1:]])
    if op in ('open_app','inspect','controls','window'):
        return workspace_call(desk, op, args, check, progress)
    if op == 'browser':
        return browser_call(desk, args, check)
    if op in ('open_url','keyboard'):
        return system_input(desk, op, args, req.get('app'), check)
    if op == 'pointer':
        return pointer(desk, args, req.get('app'), check)
    raise DeskError('Unknown tool. No input sent.')


def run(control, excluded):
    desk = Desktop(workspace=control, exclude=excluded)
    desk.gate.check_enabled()
    desk.session = Session(desk.gate.root, {'name':'PointDesk Quick tasks'}, 'live')
    desk.router = web.Router(desk)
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
            except (AppLookupError, WindowLookupError) as error:
                # Return a correctable lookup to the model. Transport failures
                # and uncertain writes still end the turn without a second try.
                result = dict(ok=False, input_sent=False, lookup=str(error))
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
                if req['op']=='reset':
                    if current:
                        current[1].cancel()
                    executor.submit(desk.router.close)
                    continue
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
            desk.router.close()
            desk.session.close()
