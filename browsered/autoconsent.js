// SPDX-License-Identifier: MPL-2.0
// Direct refusal selectors adapted from @duckduckgo/autoconsent 19.4.0
// https://registry.npmjs.org/@duckduckgo/autoconsent/-/autoconsent-19.4.0.tgz
// lib/cmps/{onetrust,cookiebot}.ts and rules/rules.json. See autoconsent.LICENSE.
async reject => {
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
  if (!matches.length) return 'none';
  if (matches.length !== 1) return 'ambiguous';
  const {banner,button} = matches[0];
  if (/login|sign[-_]?in|auth|captcha|challenge|checkout/i.test(location.pathname) ||
      document.querySelector('input[type=password],input[autocomplete=one-time-code],iframe[src*="captcha" i],iframe[src*="challenge" i]') ||
      !button.matches('button:enabled') || button.form || button.closest('[inert],[aria-disabled=true]') ||
      !/^(reject|decline|deny|refuse|disagree|отклонить|отказаться)(?:\s|$)/i.test(button.innerText.trim())) return 'protected';
  const r = button.getBoundingClientRect();
  if (!button.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))) return 'covered';
  if (globalThis.attempted) return 'uncertain';
  if (!reject) return 'detected';
  globalThis.attempted = true;
  button.click();
  for (let i=0; i<10 && banner.isConnected && visible(banner); i++) {
    await new Promise(resolve => setTimeout(resolve,30));
  }
  return banner.isConnected && visible(banner) ? 'uncertain' : 'dismissed';
}
