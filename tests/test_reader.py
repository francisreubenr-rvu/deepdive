"""The page reader: what text it sees, which addresses it opens, and what it says when it cannot."""

import os, email.message, pathlib, sys, tempfile, unittest
from unittest.mock import patch

BASE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / 'backend'))
import deepdive_engine as d
import director_discovery
import monitoring as m
import snapshots


def headers(kind='text/html', **more):
    h = email.message.Message()
    h['Content-Type'] = kind + '; charset=utf-8'
    for k, v in more.items():
        h[k] = v
    return h


class Site:
    """A fake public web. Keys are addresses, values are (status, headers, body)."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def read(self, url, limit, deadline):
        self.asked.append(url)
        page = self.pages.get(url)
        if page is None:
            return 404, headers(), b''
        if isinstance(page, str):
            page = (200, headers('text/plain' if url.endswith('robots.txt') else 'text/html'), page)
        return page[0], page[1], page[2].encode()


def fetch(url, pages):
    site = Site(pages)
    with patch.object(m, '_read', site.read):
        return m.fetch_public_text(url), site.asked


def visible(html):
    p = m._Visible()
    p.feed(html)
    p.close()
    return ' '.join(' '.join(p.parts).split())


class VisibleText(unittest.TestCase):
    def test_unclosed_tags_in_a_menu_do_not_hide_the_page(self):
        for menu in (
            '<nav><ul><li><a href=/>Home</a><li><a href=/b>About</a></ul></nav>',
            '<header><p>Menu</header>',
            '<nav><div><span>Menu</div></nav>',
            '<nav><img src=x><br>Menu</nav>',
            '<select><option>One<option>Two</select>',
            '<svg><g><path d=x></svg>',
            '<footer><table><tr><td>Menu</table></footer>',
            '<div style="display: none"><p>Menu<p>More</div>',
            '<div><nav><b>Menu</div>',
        ):
            self.assertEqual(visible(menu + '<p>Acme has 1,900 employees.'), 'Acme has 1,900 employees.', menu)

    def test_a_missing_head_end_tag(self):
        self.assertEqual(visible('<html><head><title>T</title><meta name=x><body><h1>Acme</h1>'), 'Acme')
        self.assertEqual(visible('<html><head><title>T</title><link rel=x><h1>Acme</h1>'), 'Acme')

    def test_a_menu_that_is_never_closed_ends_at_the_main_content(self):
        self.assertEqual(visible('<body><nav><a>Home</a><main><p>Acme</p></main>'), 'Acme')

    def test_hidden_text_stays_hidden(self):
        for html in (
            '<div hidden><p>secret</p></div>',
            '<div hidden></span></p>secret</div>',
            '<p hidden>secret',
            '<div aria-hidden=true><div>x</div>secret</div>',
            '<span style="visibility:hidden">secret</span>',
            '<script>secret</script>',
            '<style>secret</style>',
            '<table><tr hidden><td>secret</td></tr></table>',
            '<ul><li hidden>secret<li>seen</ul>',
            '<template><p>secret</template>',
        ):
            self.assertNotIn('secret', visible('<p>a</p>' + html + '<p>b</p>'), html)
            self.assertTrue(visible('<p>a</p>' + html + '</div><p>b</p>').endswith('b'), html)

    def test_a_hostile_page_is_read_in_reasonable_time(self):
        import time

        start = time.monotonic()
        for html in (
            '<nav><table><td>' + '<div>' * 60000 + '</nav>' * 60000,
            '<a>' * 200000,
            '<li><p>' * 90000 + '</ul>' * 1000,
        ):
            visible(html)
        self.assertLess(time.monotonic() - start, 15)

    def test_the_snapshot_and_link_readers_share_the_fix(self):
        html = (
            '<head><title>Acme</title></head><nav><ul><li>Home<li>About</ul></nav><p>'
            + 'Acme builds robots for warehouses. ' * 8
            + '<a href="/team">Our team</a>'
        )
        page = snapshots._capture_response('https://acme.com/', 'https://acme.com/', headers(), html.encode())
        self.assertIn('Acme builds robots', page.text)
        self.assertNotIn('Home', page.text)
        links = director_discovery._Anchors()
        links.feed('<form><p>Search</form><button><b>Go</button>' + html)
        self.assertEqual([x[0] for x in links.items], ['/team'])


class Addresses(unittest.TestCase):
    def test_a_page_keeps_its_own_parameters_and_loses_trackers(self):
        self.assertEqual(
            m.page_url('https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=x&fbclid=abc#t=1'),
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
        )
        self.assertEqual(m.page_url('https://acme.com/news?id=12&page=2'), 'https://acme.com/news?id=12&page=2')
        self.assertEqual(m.page_url('https://acme.com/?utm_medium=email'), 'https://acme.com/')

    def test_a_link_that_carries_access_is_refused(self):
        for query in (
            'token=abc',
            'access_token=abc',
            'X-Amz-Signature=abc',
            'sig=1',
            'session_id=1',
            'api_key=1',
            'a=1&PASSWORD=x',
            'code=123',
            'x=' + 'a1' * 20,
            'user=me@acme.com',
            'user=me%40acme.com',
            'to%6ben=abc',
            'add-to-cart=5',
            'action=delete',
            'a=1&' * 40,
        ):
            with self.assertRaises(m.MonitorError, msg=query):
                m.page_url('https://acme.com/page?' + query)

    def test_the_network_guards_are_unchanged(self):
        for url in (
            'http://acme.com/',
            'https://10.0.0.1/?a=1',
            'https://localhost/?a=1',
            'https://a:b@acme.com/?a=1',
            'https://acme.com:8443/?a=1',
            'https://acme.internal/?a=1',
            'https://acme.com/?a=1\\b',
            'https://acme.com/?a= b',
        ):
            with self.assertRaises(m.MonitorError, msg=url):
                m.page_url(url)

    def test_other_lanes_still_refuse_parameters(self):
        with self.assertRaises(m.MonitorError):
            m._url('https://acme.com/?id=1')

    def test_the_request_and_the_robots_check_both_include_the_parameters(self):
        text, asked = fetch(
            'https://acme.com/news?id=12',
            {
                'https://acme.com/robots.txt': 'User-agent: *\nDisallow: /news?id=13',
                'https://acme.com/news?id=12': '<p>Twelve',
            },
        )
        self.assertEqual((text, asked[-1]), ('Twelve', 'https://acme.com/news?id=12'))
        with self.assertRaisesRegex(m.MonitorError, 'robots policy'):
            fetch(
                'https://acme.com/news?id=13',
                {
                    'https://acme.com/robots.txt': 'User-agent: *\nDisallow: /news?id=13',
                    'https://acme.com/news?id=13': '<p>x',
                },
            )
        self.assertEqual(m._target(m.urlsplit('https://acme.com/news?id=12')), '/news?id=12')

    def test_monitors_accept_a_page_with_parameters(self):
        with tempfile.TemporaryDirectory() as folder:
            store = m.MonitorStore(folder)
            row = store.add('https://acme.com/news?id=12&utm_source=x')
            self.assertEqual(row['url'], 'https://acme.com/news?id=12')
            with self.assertRaises(ValueError):
                store.add('https://acme.com/news?token=abc')


class RobotsRules(unittest.TestCase):
    page = {'https://acme.com/about': '<p>Acme'}

    def setUp(self):
        getattr(m, '_NEXT_VISIT', {}).clear()

    def test_a_web_page_served_as_robots_blocks_nothing(self):
        robots = (200, headers('text/html'), '<!doctype html><html><body>Welcome: to Acme</body></html>')
        self.assertEqual(
            fetch('https://acme.com/about', {**self.page, 'https://acme.com/robots.txt': robots})[0], 'Acme'
        )

    def test_rules_served_with_the_wrong_type_still_count(self):
        robots = (200, headers('text/html'), 'User-agent: *\nDisallow: /')
        with self.assertRaisesRegex(m.MonitorError, 'robots policy'):
            fetch('https://acme.com/about', {**self.page, 'https://acme.com/robots.txt': robots})

    def test_a_redirected_robots_file_is_followed(self):
        moved = (301, headers(Location='https://www.acme.com/robots.txt'), '')
        pages = {
            **self.page,
            'https://acme.com/robots.txt': moved,
            'https://www.acme.com/robots.txt': 'User-agent: *\nDisallow: /private',
        }
        self.assertEqual(fetch('https://acme.com/about', pages)[0], 'Acme')
        with self.assertRaises(m.MonitorError):
            fetch('https://acme.com/private', {**pages, 'https://acme.com/private': 'x'})

    def test_an_unavailable_robots_file_still_refuses(self):
        for code in (401, 403, 500, 503):
            with self.assertRaisesRegex(m.MonitorError, 'policy'):
                fetch('https://acme.com/about', {**self.page, 'https://acme.com/robots.txt': (code, headers(), '')})

    def test_a_crawl_delay_is_waited_for_not_refused(self):
        pages = {
            **self.page,
            'https://acme.com/robots.txt': 'User-agent: *\nCrawl-delay: 5',
            'https://acme.com/team': '<p>Team',
        }
        waits = []
        with patch.object(m.time, 'sleep', waits.append):
            self.assertEqual(fetch('https://acme.com/about', pages)[0], 'Acme')
            self.assertEqual(waits, [])  # nothing was read there before
            self.assertEqual(fetch('https://acme.com/team', pages)[0], 'Team')
        self.assertEqual(len(waits), 1)
        self.assertAlmostEqual(waits[0], 5, delta=0.5)

    def test_a_long_delay_is_reported(self):
        pages = {**self.page, 'https://acme.com/robots.txt': 'User-agent: *\nRequest-rate: 1/10m'}
        fetch('https://acme.com/about', pages)
        with self.assertRaisesRegex(m.MonitorError, 'longer pauses'):
            fetch('https://acme.com/about', pages)
        with self.assertRaisesRegex(m.MonitorError, 'longer pauses'):
            fetch(
                'https://acme.com/about',
                {**self.page, 'https://acme.com/robots.txt': 'User-agent: *\nCrawl-delay: soon'},
            )

    def test_lanes_that_do_not_wait_still_treat_a_delay_as_a_refusal(self):
        self.assertFalse(m._robots_allows(b'User-agent: *\nCrawl-delay: 5', '/about'))
        self.assertTrue(m._robots_allows(b'User-agent: *\nCrawl-delay: 0', '/about'))


class ReasonsForUnreadPages(unittest.TestCase):
    def test_every_unread_result_has_a_reason(self):
        rows = [
            {'url': u, 'title': 'T', 'content': 'Lead'}
            for u in (
                'https://acme.com/',
                'https://acme.com/blocked',
                'https://acme.com/app',
                'https://acme.com/gone',
                'https://acme.com/loading',
                'https://acme.com/x?token=hunter2',
            )
        ]
        rows += [{'url': f'https://acme.com/p{i}', 'title': 'T', 'content': 'Lead'} for i in range(24)]
        site = Site(
            {
                'https://acme.com/robots.txt': 'User-agent: *\nDisallow: /blocked',
                'https://acme.com/': '<p>Acme builds robots that move boxes around large warehouses in Europe.',
                'https://acme.com/blocked': 'x',
                'https://acme.com/app': '<script>render()</script>',
                'https://acme.com/loading': '<p>Loading Sorry to interrupt CSS Error Refresh',
                **{f'https://acme.com/p{i}': '<p>P' for i in range(24)},
            }
        )
        seen = {}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, {'TAVILY_API_KEY': 'test-only'}),
            patch.object(d, 'http_json', lambda *a, **k: {'results': rows}),
            patch.object(m, '_read', site.read),
        ):
            run = d.Run(
                {'as_of': '2026-12-28', 'search_cap': 1, 'call_cap': 1},
                lambda **kw: seen.update(kw),
                lambda: False,
                None,
                pathlib.Path(folder),
            )
            run.collect(['acme'])
            receipts = (pathlib.Path(folder) / 'source-receipts.json').read_text()
        why = {r['url'].removeprefix('https://acme.com'): r['reason'] for r in seen['unread_pages']}
        self.assertIn('robots policy', why['/blocked'])
        self.assertIn('without running its scripts', why['/app'])
        self.assertIn('without running its scripts', why['/loading'])
        self.assertIn('HTTP 404', why['/gone'])
        self.assertIn('private key', why['acme.com'])
        self.assertIn('at most 24 pages', why['/p23'])
        self.assertNotIn('/', why)
        self.assertNotIn('hunter2', receipts + str(seen))
        self.assertIn('robots policy', receipts)


if __name__ == '__main__':
    unittest.main(verbosity=2)
