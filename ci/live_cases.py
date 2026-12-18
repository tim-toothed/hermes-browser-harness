"""Public, read-only navigation tasks; no signed-in profiles."""
import json
import re

cases = {}
for site, domain in [('ozon','www.ozon.ru'), ('wb','www.wildberries.ru')]:
    cases[site] = f'На https://{domain}/ найди через поиск «термос Арктика 1 л». Открой карточку одной подходящей модели. Сообщи название, артикул, видимую цену в рублях и ссылку на карточку. Только просмотр, без входа в аккаунт и действий с капчей.'
cases['instagram'] = 'Открой https://www.instagram.com/nasa/ и найди одну доступную публикацию. Перейди в неё, пришли ссылку и первые пять слов подписи дословно. Только просмотр. При требовании входа, капче или блокировке остановись и сообщи причину.'


def evaluate(case, tools, answer):
    outputs = []
    for name, text in tools:
        if name != 'browser_exec':
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(text[text.index('{'):])
            outputs.append(str(data.get('output') or data.get('error') or data.get('stderr') or ''))
        except (ValueError, AttributeError):
            continue
    evidence = '\n'.join(outputs)
    print('case:', case, 'answer:', answer[:750])
    for item in outputs:
        print('observed:', item[:420], item[420:][-220:])
    patterns = {'ozon': r'ozon\.ru/product/[^\s?]*?(\d{5,})/',
                'wb': r'wildberries\.ru/catalog/(\d+)/detail',
                'instagram': r'instagram\.com/(?:nasa/)?(?:p|reel)/([\w-]+)'}
    for output in outputs:
        if "'items': [" in output:
            print('group evidence:', output.count("'actions': ["), 'rows, linked:',
                  bool(re.search(patterns[case], output.split("'items': [",1)[1], re.I)))
    ids = lambda text: set(re.findall(patterns[case], text, re.I))
    checks = {'detail_link_in_trace': bool(ids(answer) & ids(evidence))}
    if case == 'instagram':
        words = lambda text: re.findall(r'\w+', text.casefold())
        caption = words(answer)
        observed = ' '.join(words(evidence))
        checks['caption_overlap'] = any(' '.join(caption[i:i+5]) in observed for i in range(len(caption)-4))
    else:
        def amounts(text):
            for escape in (r'\xa0', r'\u202f', r'\u2009'):
                text = text.replace(escape, ' ')
            return {re.sub(r'\s+', '', n) for n in re.findall(
                r'(?<!\d)(\d{1,3}(?:[ \u00a0\u2009\u202f]\d{3})+|\d+)\s*(?:₽|руб)', text.lower())}

        detail = []
        for item in outputs:
            locations = re.findall(r"""(?:['"](?:url|location|current_url)['"]\s*:\s*['"]|^\s*)https?://[^\s'\"]+""", item, re.M)
            if any(ids(loc) & ids(answer) for loc in locations):
                detail.append(item)
        checks['detail_observed'] = bool(detail)
        checks['price_overlap'] = any(amounts(answer) & amounts(item) for item in detail)
        checks['product'] = any('арктика' in item.lower() for item in detail)
        print('detail prices:', sorted(amounts('\n'.join(detail)))[:12])
    return checks
