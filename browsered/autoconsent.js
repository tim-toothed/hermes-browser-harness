// SPDX-License-Identifier: MPL-2.0
// Direct refusal selectors adapted from @duckduckgo/autoconsent 19.4.0
// https://registry.npmjs.org/@duckduckgo/autoconsent/-/autoconsent-19.4.0.tgz
// lib/cmps/{onetrust,cookiebot}.ts and rules/rules.json. See autoconsent.LICENSE.
async ([reject, acknowledge, host, selectors]) => {
  if (host !== location.hostname) return 'uncertain';
  const rules = [
    ['#onetrust-banner-sdk', '#onetrust-reject-all-handler'],
    ['#CybotCookiebotDialog', '#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll,#CybotCookiebotDialogBodyButtonDecline'],
    ['.cky-consent-container', '[data-cky-tag=reject-button]'],
    ['#didomi-notice,#didomi-popup', '#didomi-notice-disagree-button'],
    ['#shopify-pc__banner', '#shopify-pc__banner__btn-decline'],
    ['#cmplz-cookiebanner-container .cmplz-cookiebanner', '.cmplz-deny'],
    ['#gdpr-cookie-consent-bar', '#cookie_action_reject'],
    ['#acceptricsCookieBanner', '#acceptricsRejectAllBtn'],
    ['#cookie-panel-banner', '#cookie-panel-banner-reject-button'],
    ['#consentaur-banner', '.consentaur-btn-reject'],
  ];
  const visible = e => e.checkVisibility({opacityProperty:true,visibilityProperty:true}) && e.getClientRects().length;
  const matches = [];
  for (const [root, selector] of rules) {
    for (const banner of document.querySelectorAll(root)) {
      if (!visible(banner) || !/cookie|куки/i.test(banner.innerText)) continue;
      for (const button of banner.querySelectorAll(selector)) {
        if (visible(button)) matches.push({banner,button});
      }
    }
  }
  if (!matches.length) {
    const candidates = new Map();
    for (const selector of selectors) {
      let boxes;
      try { boxes = document.querySelectorAll(selector); } catch { continue; }
      for (const banner of boxes) {
        if (!visible(banner) || banner.matches('body,html,form') ||
            banner.querySelector('input,select,textarea,form,[contenteditable]')) continue;
        const text = banner.innerText || '';
        if (text.length > 650 || !/cookies?|куки/i.test(text)) continue;
        const controls = [...banner.querySelectorAll('button,[role=button]')].filter(visible);
        for (const button of controls) {
          const label = button.innerText?.trim() || '';
          const refusal = /^(reject( all)?|decline( all)?|deny all|отклонить( все)?|отказаться)$/i.test(label);
          const notice = controls.length === 1 && /^(окей|понятно|ок|ok)$/i.test(label) &&
            /используем|использует|uses? cookies/i.test(text) &&
            !/настро|отказ|отклон|соглас|принима|разреша|подтвержда|settings|reject|manage|agree|accept|consent|allow/i.test(text);
          if (refusal || notice) candidates.set(button, {banner,button,notice});
        }
      }
    }
    matches.push(...candidates.values());
  }
  if (!matches.length) return 'none';
  if (matches.length !== 1) return 'ambiguous';
  const {banner,button,notice} = matches[0];
  if (/login|sign[-_]?in|auth|captcha|challenge|checkout/i.test(location.pathname) ||
      document.querySelector('input[type=password],input[autocomplete=one-time-code],iframe[src*="captcha" i],iframe[src*="challenge" i]') ||
      !button.matches('button:enabled') || button.form || button.closest('[inert],[aria-disabled=true]') ||
      !notice && !/^(reject|decline|deny|refuse|disagree|отклонить|отказаться)(?:\s|$)/i.test(button.innerText.trim())) return 'protected';
  const r = button.getBoundingClientRect();
  if (!button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))) return 'covered';
  if (globalThis.attempted) return 'uncertain';
  if (notice ? !acknowledge : !reject) return notice ? 'notice' : 'detected';
  globalThis.attempted = true;
  button.click();
  const stillOpen = () => banner.isConnected && visible(banner) &&
    (banner.innerText.trim() !== '' || banner.querySelector('button'));
  for (let i=0; i<30 && stillOpen(); i++) {
    await new Promise(resolve => setTimeout(resolve,30));
  }
  return stillOpen() ? 'uncertain' : 'dismissed';
}
