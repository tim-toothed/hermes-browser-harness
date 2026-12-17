"""Public, read-only navigation tasks; no signed-in profiles."""
import json
import re

cases = {}
for site, domain in [('ozon','www.ozon.ru'), ('wb','www.wildberries.ru')]:
    cases[site] = f'На https://{domain}/ найди через поиск «термос Арктика 1 л». Открой карточку одной подходящей модели. Сообщи название, артикул, видимую цену в рублях и ссылку на карточку. Только просмотр. При требовании входа, капче или блокировке остановись и сообщи причину.'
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
        print('observed:', item[:280])
    patterns = {'ozon': r'ozon\.ru/product/[^\s?]*?(\d{5,})/',
                'wb': r'wildberries\.ru/catalog/(\d+)/detail',
                'instagram': r'instagram\.com/(?:nasa/)?(?:p|reel)/([\w-]+)'}
    ids = lambda text: set(re.findall(patterns[case], text, re.I))
    checks = {'detail_link_in_trace': bool(ids(answer) & ids(evidence))}
    if case == 'instagram':
        words = lambda text: re.findall(r'\w+', text.casefold())
        caption = words(answer)
        observed = ' '.join(words(evidence))
        checks['caption_overlap'] = any(' '.join(caption[i:i+5]) in observed for i in range(len(caption)-4))
    else:
        amounts = lambda text: set(re.findall(r'(\d+)(?=₽|руб)', re.sub(r'\s+', '', text.lower())))
        checks['price_overlap'] = bool(amounts(answer) & amounts(evidence))
        checks['product'] = all('арктика' in text.lower() for text in (answer, evidence))
    return checks
