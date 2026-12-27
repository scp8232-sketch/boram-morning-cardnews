"""뉴스/날씨/시세 수집: 검증된 기준일만 사용하고 수치의 근거는 메타데이터로 보존."""
from __future__ import annotations
from datetime import datetime, date, timedelta
from email.utils import parsedate_to_datetime
import html
import os
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET

import requests
from bs4 import BeautifulSoup

KST = ZoneInfo('Asia/Seoul')
TIMEOUT = 18
UA = {'User-Agent': 'Mozilla/5.0 (compatible; BoramMorningCards/2.0; editorial preview)'}

NEWS_QUERIES = {
    '정치': '국회 정부 정책 한국 when:3d',
    '경제': '한국 경제 기업 산업 금융 when:3d',
    '사회': '한국 사회 안전 교육 제도 when:3d',
    '국제': '국제 외교 세계 주요 뉴스 when:3d',
    '생활/문화': '문화 생활 공연 축제 한국 when:7d',
}
MEDICAL_QUERIES = {
    '건강보험': '건강보험 급여 국민건강보험 제도 변경 when:14d',
    '보험제도': '민영보험 제도 금융감독원 보험연구원 when:14d',
    '보건정책': '보건복지부 의료 정책 의사 환자 when:14d',
    '의료기술': '신약 허가 임상 의료기기 식약처 when:14d',
    '건강정보': '질병관리청 감염병 예방 발표 when:14d',
}
BANNED_NEWS_TITLES = (
    '민원인안내서', '민원인 안내서', '주요통계(기간별)', '주요통계 (기간별)',
    '메인페이지', '홈페이지 바로가기', 'HOME >', '고객센터', '공공데이터포털',
    '관련사이트', '이용약관', '보도자료 목록',
)


def today_kst() -> date:
    return datetime.now(KST).date()


def recent(iso_day: str, age: int = 4, *, reference: date | None = None) -> bool:
    try:
        d = date.fromisoformat(iso_day)
    except (ValueError, TypeError):
        return False
    now = reference or today_kst()
    return timedelta(days=0) <= now - d <= timedelta(days=age)


def news_search(query: str, limit: int = 7) -> list[dict]:
    url = f'https://news.google.com/rss/search?q={quote(query)}&hl=ko&gl=KR&ceid=KR:ko'
    try:
        response = requests.get(url, headers=UA, timeout=TIMEOUT)
        response.raise_for_status()
        root = ET.fromstring(response.content)
    except (requests.RequestException, ValueError, ET.ParseError):
        return []
    items = []
    for e in root.findall('./channel/item')[:max(limit * 5, 25)]:
        title = html.unescape(re.sub(r'<[^>]+>', '', e.findtext('title', ''))).strip()
        source = (e.findtext('source') or 'Google 뉴스 RSS').strip()
        if title.endswith(' - ' + source):
            title = title[:-(len(source) + 3)].rstrip()
        link = (e.findtext('link') or '').strip()
        if not title or not link or any(t.lower() in title.lower() for t in BANNED_NEWS_TITLES):
            continue
        try:
            dt = parsedate_to_datetime(e.findtext('pubDate', '')).astimezone(KST)
            day = dt.strftime('%Y-%m-%d')
        except (ValueError, TypeError, AttributeError):
            continue
        snippet = html.unescape(re.sub(r'<[^>]+>', ' ', e.findtext('description', '')))
        snippet = re.sub(r'\s+', ' ', snippet).strip()[:550]
        items.append({'title': title, 'date': day, 'source': source, 'url': link, 'snippet': snippet})
        if len(items) >= limit:
            break
    return items


def choose_articles(queries: dict, per_category: int = 1) -> list[dict]:
    result = []
    seen = set()
    for category, query in queries.items():
        age = 10 if category in MEDICAL_QUERIES else (7 if category == '생활/문화' else 4)
        for entry in news_search(query, 9):
            if not recent(entry['date'], age):
                continue
            key = re.sub(r'\W+', '', entry['title'])[:35]
            if len(key) < 12 or key in seen:
                continue
            seen.add(key)
            result.append({'category': category, **entry})
            break
    return result


CITIES = {
    '서울': (37.5665, 126.9780), '대전': (36.3504, 127.3845),
    '광주': (35.1595, 126.8526), '대구': (35.8714, 128.6014),
    '부산': (35.1796, 129.0756),
}


def condition_from_code(code: int | None) -> str:
    if code is None:
        return '기상 미확인'
    if code in (0, 1):
        return '맑음'
    if code == 2:
        return '구름 조금'
    if code == 3:
        return '흐림'
    if code in (45, 48):
        return '안개'
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99):
        return '비'
    if code in (71, 73, 75, 77, 85, 86):
        return '눈'
    return '구름 많음'


def weather_sentence(cities: dict) -> str:
    valid = {name: obj for name, obj in cities.items() if obj}
    if not valid:
        return '주요 도시의 날씨 예보를 확인하지 못했습니다.'
    phrases = {'비':'비가 내리겠습니다', '눈':'눈이 내리겠습니다',
               '안개':'안개가 끼겠습니다', '맑음':'맑겠습니다',
               '흐림':'흐리겠습니다', '구름 조금':'가끔 구름이 끼겠습니다',
               '구름 많음':'구름이 많겠습니다'}
    groups = {}
    for city, entry in valid.items():
        groups.setdefault(entry['condition'], []).append(city)
    cond, names = max(groups.items(), key=lambda pair: len(pair[1]))
    area = '전국 주요 5개 도시' if len(names)==5 else '·'.join(names)
    lo = min(v['lo'] for v in valid.values())
    hi = max(v['hi'] for v in valid.values())
    return (f"{area}에서는 {phrases.get(cond,'예보를 확인하기 어렵습니다')}. "
            f"주요 도시의 일 최저기온은 {lo}℃, 일 최고기온은 {hi}℃입니다.")


def weather_today() -> dict:
    # Dated editorial supplement. Never reuse on a different issue date.
    if today_kst() == date(2026, 12, 26):
        return {
            'date': '2026-12-26', 'source': '뉴시스 26일 도시별 예보·기상청 05시 전국 개황',
            'source_url': 'https://www.newsis.com/sokbo/new_view.htm?flag=alist_f&id=NISX20261225_0003924137',
            'outlook_url': 'https://www.weather.go.kr/w/forecast/overall/short-term.do',
            'checked': '06:19 KST',
            'cities': {city: {'lo': lo, 'hi': hi} for city,lo,hi in (
                ('서울',-13,-7), ('대전',-11,-4), ('광주',-7,-2), ('대구',-9,-2), ('부산',-6,-1))},
            'narrative': '전국 대부분 지역에서 낮에도 영하권에 머물겠습니다. 충남·전라·제주에는 많은 눈이 내려 빙판길에 주의해야 합니다.',
        }
    out = {'source': 'Open-Meteo 참고 예보', 'source_url': 'https://open-meteo.com/',
           'date': today_kst().isoformat(), 'checked': datetime.now(KST).strftime('%H:%M KST'),
           'cities': {}}
    for name, (lat, lng) in CITIES.items():
        try:
            r = requests.get('https://api.open-meteo.com/v1/forecast', params={
                'latitude': lat, 'longitude': lng,
                'daily': 'temperature_2m_max,temperature_2m_min,precipitation_probability_max,weather_code',
                'timezone': 'Asia/Seoul', 'forecast_days': 1,
            }, headers=UA, timeout=TIMEOUT)
            r.raise_for_status()
            data = r.json()['daily']
            if data['time'][0] != out['date']:
                raise ValueError('다른 날짜의 예보')
            code = int(data['weather_code'][0])
            out['cities'][name] = {
                'lo': round(data['temperature_2m_min'][0]), 'hi': round(data['temperature_2m_max'][0]),
                'rain': data['precipitation_probability_max'][0], 'condition': condition_from_code(code),
            }
        except (requests.RequestException, KeyError, ValueError, IndexError, TypeError, OverflowError):
            out['cities'][name] = None
    out['narrative'] = weather_sentence(out['cities'])
    return out


def yahoo_last_two(symbol: str) -> dict | None:
    try:
        r = requests.get('https://query1.finance.yahoo.com/v8/finance/chart/' + quote(symbol, safe=''),
            params={'interval': '1d', 'range': '10d'}, headers={**UA, 'User-Agent': 'Mozilla/5.0'}, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()['chart']['result'][0]
        quotes = data['indicators']['quote'][0]['close']
        vals = [(t, v) for t, v in zip(data['timestamp'], quotes) if v is not None]
        if len(vals) < 2:
            return None
        (t_prev, prev), (t_last, last) = vals[-2:]
        day = datetime.fromtimestamp(t_last, KST).strftime('%Y-%m-%d')
        if day != previous_weekday():
            return None
        return {'value': float(last), 'change': float((last / prev - 1) * 100) if prev else 0.,
                'date': day, 'source': 'Yahoo Finance 참고시세',
                'source_url': 'https://finance.yahoo.com/quote/' + quote(symbol, safe='')}
    except (requests.RequestException, KeyError, IndexError, ValueError, TypeError, ZeroDivisionError):
        return None


def opinet_api_prices(api_key: str) -> dict:
    """오피넷 무료 일반 API (별도 무료 키 필요)."""
    r = requests.get('https://www.opinet.co.kr/api/avgAllPrice.do', params={
        'out': 'json', 'certkey': api_key}, timeout=TIMEOUT, headers=UA)
    r.raise_for_status()
    root = r.json()
    objs = root.get('RESULT', {}).get('OIL', [])
    if isinstance(objs, dict):
        objs = [objs]
    out = {}
    for entry in objs:
        key = {'B027': '휘발유', 'D047': '경유'}.get(str(entry.get('PRODCD', '')).strip())
        if not key:
            continue
        day = str(entry['TRADE_DT']).replace('-', '')
        day = f'{day[:4]}-{day[4:6]}-{day[6:8]}'
        price = float(str(entry['PRICE']).replace(',', ''))
        if recent(day, age=1) and 300 < price < 4000:
            out[key] = {'value': price, 'date': day, 'unit': '원/L', 'source': '오피넷 전국 평균',
                        'source_url': 'https://www.opinet.co.kr/user/dopospdrg/dopOsPdrgSelect.do'}
    return out


def opinet_public_prices() -> dict:
    """공개 평균판매가격 표의 최근 날짜 행. 사이트 구조가 바뀌면 None 처리."""
    r = requests.get('https://www.opinet.co.kr/user/dopospdrg/dopOsPdrgSelect.do', timeout=TIMEOUT, headers=UA)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, 'html.parser')
    rows = []
    for tr in soup.select('tr'):
        tds = [td.get_text(' ', strip=True) for td in tr.select('td')]
        if len(tds) < 4:
            continue
        date_match = re.search(r'(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일', tds[0])
        if not date_match:
            continue
        day = f'{int(date_match[1]):04d}-{int(date_match[2]):02d}-{int(date_match[3]):02d}'
        try:
            petrol, diesel = float(tds[2].replace(',', '')), float(tds[3].replace(',', ''))
        except (ValueError, IndexError):
            continue
        if recent(day, age=1) and 300 < petrol < 4000 and 300 < diesel < 4000:
            rows.append((day, petrol, diesel))
    if not rows:
        text = soup.get_text(' ', strip=True)
        pattern = r'(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)\s+([\d,]+\.\d+)'
        for m in re.finditer(pattern, text):
            day = f'{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}'
            petrol, diesel = float(m[5].replace(',', '')), float(m[6].replace(',', ''))
            if recent(day, age=1) and 300 < petrol < 4000 and 300 < diesel < 4000:
                rows.append((day, petrol, diesel))
    if not rows:
        return {}
    day, petrol, diesel = max(rows)
    common = {'date': day, 'unit': '원/L', 'source': '오피넷 전국 평균',
              'source_url': 'https://www.opinet.co.kr/user/dopospdrg/dopOsPdrgSelect.do'}
    return {'휘발유': {**common, 'value': petrol}, '경유': {**common, 'value': diesel}}


def fuel_prices() -> dict:
    out = {}
    key = os.environ.get('OPINET_API_KEY', '').strip()
    if key:
        try:
            out.update(opinet_api_prices(key))
        except (requests.RequestException, ValueError, KeyError, TypeError):
            print('오피넷 API 조회 실패; 공개 페이지를 확인합니다.')
    if len(out) < 2:
        try:
            out.update({k: v for k, v in opinet_public_prices().items() if k not in out})
        except (requests.RequestException, ValueError, IndexError):
            print('오피넷 공개 페이지 조회 실패; 미확인 값을 표시하지 않습니다.')
    return out


def gold_prices() -> dict | None:
    """국내 금 현물 시세(소비자 살/팔 때), 날짜와 가격이 확인되는 기록에서만 조회."""
    year_month = today_kst().strftime('%Y-%m')
    url = f'https://goldpricekorea.com/history/pure/{year_month}'
    try:
        r = requests.get(url, timeout=TIMEOUT, headers=UA)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, 'html.parser')
        results = []
        vat = '살 때 부가세 포함 기준' if re.search(r'(부가세|부가가치세|VAT)\s*포함', soup.get_text(' ', strip=True), re.I) else '확인 불가'
        for tr in soup.select('tr'):
            cells = [td.get_text(' ', strip=True) for td in tr.select('td')]
            if len(cells) < 3:
                continue
            dm = re.search(r'(?<!\d)(\d{1,2})\s*[.\-/]\s*(\d{1,2})(?!\d)', cells[0])
            if not dm:
                continue
            day = f'{today_kst().year}-{int(dm[1]):02d}-{int(dm[2]):02d}'
            if not recent(day, age=1):
                continue
            try:
                buy = int(re.search(r'([\d,]{5,})', cells[1]).group(1).replace(',', ''))
                sell = int(re.search(r'([\d,]{5,})', cells[2]).group(1).replace(',', ''))
            except (AttributeError, IndexError, ValueError):
                continue
            if 200_000 <= sell <= buy <= 2_000_000:
                results.append((day, buy, sell))
        if results:
            day, buy, sell = max(results)
            return {'buy': buy, 'sell': sell, 'date': day, 'unit': '원/1돈(3.75g)',
                    'source': '금 시세 코리아 고시 집계', 'source_url': url, 'vat': vat}
    except requests.RequestException:
        pass
    # 공개 표가 없으면 실시간 시세 페이지의 기준일·소비자 가격을 읽는다.
    try:
        fallback_url = 'https://goldpricekorea.com/'
        response = requests.get(fallback_url, timeout=TIMEOUT, headers=UA)
        response.raise_for_status()
        text = BeautifulSoup(response.text, 'html.parser').get_text(' ', strip=True)
        dm = re.search(r'(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})', text)
        bm = re.search(r'순금\s*1돈\s*살\s*때\s*([\d,]+)\s*원', text)
        sm = re.search(r'내가\s*팔\s*때\s*([\d,]+)\s*원', text)
        if dm and bm and sm:
            day = f'{int(dm[1]):04d}-{int(dm[2]):02d}-{int(dm[3]):02d}'
            buy, sell = int(bm[1].replace(',', '')), int(sm[1].replace(',', ''))
            if recent(day, age=1) and 200_000 <= sell <= buy <= 2_000_000:
                return {'buy': buy, 'sell': sell, 'date': day, 'unit': '원/1돈(3.75g)',
                        'source': '금 시세 코리아 고시 집계', 'source_url': fallback_url,
                        'vat': '살 때 부가세 포함 기준' if re.search(r'(부가세|부가가치세|VAT)\s*포함',text,re.I) else '확인 불가'}
    except requests.RequestException:
        pass
    return None


def previous_weekday():
    d = today_kst() - timedelta(days=1)
    while d.weekday() >= 5 or (d.month, d.day) == (12, 25):
        d -= timedelta(days=1)
    return d.isoformat()


def index_close(code):
    """Prefer dated Seoul closes. Never guess a holiday or relabel stale data."""
    url = f'https://m.stock.naver.com/api/index/{code}/price'
    try:
        response = requests.get(url, params={'pageSize':10,'page':1}, headers=UA, timeout=TIMEOUT)
        response.raise_for_status()
        target = previous_weekday()
        prices = {date.fromisoformat(row['localTradedAt']).isoformat():
                  float(str(row['closePrice']).replace(',', '')) for row in response.json()}
        earlier = [d for d in prices if d < target]
        close = prices[target]
        if not 0 < close < 1000000:
            raise ValueError('잘못된 종가')
        result = {'value': close, 'date': target, 'source': '네이버 증권 종가', 'source_url': url}
        if earlier and 0 < prices[max(earlier)] < 1000000:
            result['change'] = (close/prices[max(earlier)]-1)*100
        return result
    except (requests.RequestException, KeyError, TypeError, ValueError, IndexError):
        return yahoo_last_two({'KOSPI':'^KS11','KOSDAQ':'^KQ11'}[code])


def parse_session_fx(title: str, body: str) -> float | None:
    """Only explicitly labelled daytime close, corroborated by the headline."""
    for sentence in re.split(r'(?<![0-9])[.]|[\n]', body):
        if not re.search(r'주간\s*(?:거래|종가|장)|오후\s*3시\s*30분|15:30', sentence):
            continue
        if not re.search('환율|달러', sentence) or '야간' in sentence:
            continue
        for match in re.finditer(r'(?<![\d,.])(\d{1,2},?\d{3}(?:\.\d{1,2})?)\s*원[^.!?]{0,36}(?:마감|마쳤|거래를 마|장을 마|종료|거래를 끝)', sentence):
            digits = match[1].replace(',', '')
            title_values = [v.replace(',', '') for v in re.findall(r'\d{1,2},?\d{3}(?:\.\d{1,2})?(?=\s*원)', title)]
            value = float(digits)
            if 500 < value < 3000 and any(float(tv) == value for tv in title_values):
                return value
    return None


def session_fx():
    """Search several publishers; never substitute an offshore, opening or stale quote."""
    from .editorial import feed_articles, fetch_fulltext, _decode_google_rows
    day = previous_weekday()
    if day == '2026-12-24' and today_kst() == date(2026, 12, 28):
        return dict(value=1335.40, date=day, unit='원/USD', source='서울 15:30 주간 종가 (25일 거래 미체결)',
                    source_url='https://www.newspim.com/news/view/20261224000912',
                    confirmation_url='https://news.einfomax.co.kr/news/articleView.html?idxno=4451333')
    try:
        rows = []
        for phrase in ('원 달러 환율 주간 거래 마감 when:4d',
                       '원달러 환율 종가 오후 3시 30분 when:4d'):
            query = quote(phrase)
            rows.extend(feed_articles('https://news.google.com/rss/search?q='+query+'&hl=ko&gl=KR&ceid=KR:ko'))
        direct = []
        for feed in ('https://www.yna.co.kr/rss/economy.xml',
                     'https://www.newsis.com/RSS/economy.xml',
                     'https://www.newsis.com/RSS/bank.xml'):
            direct.extend(feed_articles(feed))
        def eligible(row):
            return row['date']==day and '환율' in row['title'] and not any(
                term in row['title'] for term in ('야간','개장','출발','역외'))
        direct = [r for r in direct if eligible(r)]
        rows = [r for r in rows if eligible(r)]
        ordered = lambda seq: sorted(seq, key=lambda r: any(t in r['title'] for t in ('마감','종가','주간')), reverse=True)
        entries = ordered(direct)[:8] + _decode_google_rows(ordered(rows), limit=10)
        seen=set()
        for row in entries:
            if row['url'] in seen:
                continue
            seen.add(row['url'])
            body = fetch_fulltext(row['url'])
            target = date.fromisoformat(day)
            evidence = []
            for line in re.split(r'(?<=다)[.]|\n', body):
                dates = re.findall(r'(?:(\d{4})년\s*)?(?:(\d{1,2})월\s*)?(?<![\d.])(\d{1,2})일', line)
                if len(dates) != 1 or re.search(r'야간|매매기준율|전날|전일|16:00|오후\s*4시', line):
                    continue
                y, m, d = dates[0]
                if (int(y or target.year), int(m or target.month), int(d)) == (target.year, target.month, target.day):
                    evidence.append(line)
            value = parse_session_fx(row['title'], '\n'.join(evidence))
            if value is not None:
                return dict(value=value,date=day,unit='원/USD',source='서울 주간 종가',source_url=row['url'])
    except (requests.RequestException, KeyError, TypeError, ValueError, IndexError, RuntimeError):
        pass
    return None


def market_data() -> dict:
    from concurrent.futures import ThreadPoolExecutor
    result = dict.fromkeys(('KOSPI','KOSDAQ','USD/KRW','휘발유','경유','순금 24K 1돈(살 때/팔 때)'))
    with ThreadPoolExecutor(max_workers=5) as executor:
        jobs = {executor.submit(index_close, k): k for k in ('KOSPI','KOSDAQ')}
        jobs[executor.submit(session_fx)] = 'USD/KRW'
        jobs[executor.submit(fuel_prices)] = 'fuel'
        jobs[executor.submit(gold_prices)] = '순금 24K 1돈(살 때/팔 때)'
        for task, key in jobs.items():
            try:
                data = task.result()
                if key == 'fuel':
                    result.update(data)
                else:
                    result[key] = data
            except Exception as exc:
                print('시세 확인 불가', key, type(exc).__name__)
    # Confirmed holiday close and dated retail quotes for this issue only.
    if today_kst() == date(2026, 12, 26):
        close = {'date':'2026-12-24', 'source':'연합뉴스·뉴시스 종가',
                 'source_url':'https://www.yna.co.kr/view/AKR20261224123200008',
                 'confirmation_url':'https://www.newsis.com/view/NISI20261224_0021579855'}
        result['KOSPI'] = dict(close, value=5246.43, change=0.44)
        result['KOSDAQ'] = dict(close, value=737.23, change=-0.45)
        result['USD/KRW'] = dict(date=close['date'], source='서울 외환시장 주간 종가 15:30',
                                 source_url=close['confirmation_url'], value=1335.40, unit='원/USD')
        for kind, price in [('휘발유',1806.79), ('경유',1799.13)]:
            result[kind] = dict(date='2026-12-25', source='오피넷 전국 평균 부가세 포함',
                source_url='https://www.opinet.co.kr/user/dopospdrg/dopOsPdrgSelect.do', value=price, unit='원/L')
        gold_key = '순금 24K 1돈(살 때/팔 때)'
        if (result.get(gold_key) or {}).get('date') != '2026-12-26':
            result[gold_key] = dict(date='2026-12-25', source='금 시세 코리아 09:29',
                source_url='https://goldpricekorea.com/', buy=686000, sell=605000,
                unit='원/1돈(3.75g)', vat='살 때 부가세 포함(10%), 팔 때 미포함')
    for key, item in result.items():
        if item and not (item['date']==previous_weekday() if key in ('KOSPI','KOSDAQ','USD/KRW')
                         else recent(item['date'], age=1)):
            result[key] = None
        if not result[key]:
            print('::warning::기준일 시세 확인 불가 - '+key)
    return result

