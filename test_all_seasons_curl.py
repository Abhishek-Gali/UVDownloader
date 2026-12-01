from series_detector import detect_episode_pattern, fetch_page_html, _domain_cookies, resolve_doh_ip
from curl_cffi import requests as c_requests
from curl_cffi.curl import CurlOpt


def main():
    url = 'https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=2&e=2'
    domain = 'flixhub.cyou'

    print('Step 1: fetch main page...')
    h2 = fetch_page_html(url)
    print('Main page len:', len(h2) if h2 else None)
    print('Cookies saved in _domain_cookies:', _domain_cookies.get(domain))

    print('\nStep 2: fetch Season 1 with curl_cffi and cookies...')
    doh_ip = resolve_doh_ip(domain)
    curl_opts = {CurlOpt.RESOLVE: [f"{domain}:443:{doh_ip}"]} if doh_ip else {}
    r1 = c_requests.get(
        'https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=1&e=1',
        cookies=_domain_cookies.get(domain, {}),
        impersonate='chrome',
        curl_options=curl_opts
    )
    print('S1 status:', r1.status_code, 'len:', len(r1.text), 'is quick check:', 'quick check' in r1.text.lower())

    print('\nStep 3: fetch Season 3 with curl_cffi and cookies...')
    r3 = c_requests.get(
        'https://flixhub.cyou/watch/tv-avatar-the-last-airbender-31bsohpb?s=3&e=1',
        cookies=_domain_cookies.get(domain, {}),
        impersonate='chrome',
        curl_options=curl_opts
    )
    print('S3 status:', r3.status_code, 'len:', len(r3.text), 'is quick check:', 'quick check' in r3.text.lower())


if __name__ == '__main__':
    main()
