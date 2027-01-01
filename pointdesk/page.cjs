// The only function executed in the Playwright host. Arguments are JSON data.
// No caller-provided selectors, scripts, keys, coordinates or local filenames.
async function operate(page, r, permitted = () => true) {
  const refuse = reason => ({refused: reason});
  const secret = /password|passcode|one.time code|recovery key|verification code|security code|credit card/i;
  const protectedName = name => secret.test(name) ||
    /^(allow( .*)?|always allow.*|grant access|authorize|open system settings)$/i.test(name.trim());
  const identity = async () => {
    if (page.isClosed() || !permitted()) return null;
    const url = page.url();
    if (!/^https?:\/\//i.test(url) || /^https?:\/\/[^/]*@/i.test(url)) return null;
    const epoch = await page.evaluate(() => performance.timeOrigin);
    return page.url() === url ? {url, epoch} : null;
  };
  const doc = await identity();
  const matches = async () => {
    const now = await identity();
    return !!(now && now.url === doc.url && now.epoch === doc.epoch);
  };
  if (!doc || (r.doc && (r.doc.url !== doc.url || r.doc.epoch !== doc.epoch)))
    return refuse('changed');
  if (r.action === 'identity') return {doc};
  if (r.action === 'frame') {
    const bytes = await page.screenshot({type:'jpeg', quality:75, scale:'css', timeout:2500});
    return await matches() ? {jpeg:bytes.toString('base64')} : refuse('changed');
  }
  const locate = (role, name) => {
    const direct = page.getByRole(role, {name, exact:true});
    if (role !== 'textbox') return direct;
    const editable = page.locator('[contenteditable="true"]:not([role]),[contenteditable="plaintext-only"]:not([role])');
    return direct.or(editable.and(page.getByLabel(name,{exact:true})));
  };
  if (r.action === 'controls') {
    const controls = [];
    if (r.label) {
      let found = false;
      for (const role of r.role ? [r.role] : ['button','link','textbox','searchbox','combobox']) {
        if (protectedName(r.label)) return refuse('protected');
        const items = locate(role, r.label);
        const count = await items.count();
        if (count > 1) return refuse('ambiguous');
        if (count === 1) {
          found = true;
          if (await items.isEnabled({timeout:1000})) controls.push({role, label:r.label});
        }
      }
      if (!found && await matches()) return {doc,controls:[],unavailable:'missing',dispatched:false};
    } else {
      const tree = await page.locator('body').ariaSnapshot({timeout:2000});
      for (const line of tree.split('\n')) {
        const match = /^\s*- (button|link|textbox|searchbox|combobox) ("(?:[^"\\]|\\.)*")/.exec(line);
        if (!match || line.includes('[disabled]') || (r.role && match[1] !== r.role)) continue;
        let label;
        try { label = JSON.parse(match[2]); } catch { continue; }
        if (label && label.length <= 200 && !protectedName(label)) controls.push({role:match[1],label});
        if (controls.length > 128) break;
      }
    }
    const title=page.title ? (await page.title()).slice(0,180) : '';
    return await matches() ? {doc, title, controls:controls.slice(0,128),truncated:controls.length>128} : refuse('changed');
  }
  if (!['press','set_text','enter'].includes(r.action) || !r.doc || !r.label || protectedName(r.label))
    return refuse('protected');
  const target = locate(r.role,r.label);
  const count = await target.count();
  if (count === 0) return {unavailable:'missing', dispatched:false};
  if (count !== 1) return refuse('ambiguous');
  const element = await target.elementHandle({timeout:1200});
  try {
    const editable = r.action !== 'press';
    const valid = await element.evaluate((el, editing) => {
      if (!el.isConnected || el.closest('[inert],[aria-disabled="true"],[aria-hidden="true"]') ||
          el.matches(':disabled,input[type=password],input[type=file]') ||
          /password|one-time-code|cc-|webauthn/i.test(el.getAttribute('autocomplete') || '')) return false;
      if (!editing) return true;
      return !el.readOnly && ((el instanceof HTMLInputElement && ['search','text','url'].includes(el.type)) ||
        el instanceof HTMLTextAreaElement || el.isContentEditable);
    }, editable);
    if (!valid || !await element.isVisible() || !await element.isEnabled()) return refuse('protected');
    if (r.action === 'enter' && !await element.evaluate(el => el === el.ownerDocument.activeElement))
      return refuse('focus');
    // Pin an ElementHandle. A rerender must not redirect a write to the next match.
    if (!await matches() || await target.count() !== 1 ||
        !await target.evaluate((el, old) => el === old, element) || !permitted()) return refuse('changed');
    const options = {timeout:2200};
    if (r.action === 'press') await element.click(options);
    if (r.action === 'enter') await element.press('Enter',options);
    if (r.action === 'set_text') {
      await element.fill(r.text,options);
      // A controlled editor can immediately undo a mutation. Observe after its event handlers.
      await page.waitForTimeout(120);
      const retained = await matches() && await target.count() === 1 &&
        await target.evaluate((el,text) => (el.isContentEditable ? el.innerText : el.value) === text, r.text);
      if (!retained) return {uncertain:true};
    }
    return {ok:true,input_sent:true, retained:r.action === 'set_text' ? true : undefined};
  } finally { await element.dispose(); }
}
module.exports = operate;
