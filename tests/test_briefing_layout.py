"""Offline Umeko DAILY editions, including geometry in headless Chromium."""
import io
from pathlib import Path
import re
import runpy
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'cowork-skills/morning-briefing'
render_html = runpy.run_path(str(SKILL / 'scripts/render_html.py'))['render_html']
WIDTHS = (1280, 640)


def story(number, paragraphs=1):
    return {
        'id': f'news-{number}', 'title': f'第{number}篇报道：模型与厂商',
        'summary': f'第{number}篇的摘要。', 'source_name': '每日观察',
        'body': [f'报道{number}第{i}段。研究团队公布了新一轮的测试数据，'
                 '覆盖设备端推理、工具调用和长文本处理，并给出了各项任务的详细结果。'
                 for i in range(1, paragraphs + 1)],
        'url': f'https://example.org/news/{number}',
    }


def edition(case):
    lead = story(1)
    items = []
    data = {'lang': 'zh', 'date': '2026-12-19', 'lead_story': lead}
    if case == 'pair':
        lead.update(story(1, 9))
        follow = story(2, 12)
        follow['title'] = '新一代多模态模型发布，开发团队披露长上下文推理与端侧部署的最新进展'
        items = [follow]
    elif case == 'short':
        items = [story(2)]
    elif case == 'uneven':
        items = [story(i) for i in range(2, 9)]
        items[1]['title'] += '模型评估与部署方案的详细比较' * 5
        items[1]['summary'] = '设备端推理在真实任务中的表现。' * 9
    elif case == 'missing':
        lead['image'] = 'missing-file.webp'
        items = [story(2), story(3)]
        items[0]['image'] = 'data:image/png;base64,YWJj'
    elif case == 'full':
        items = [story(i) for i in range(2, 10)]
        items[0]['image'] = str(SKILL / 'assets/yanami-mascot.webp')
        data['umeko_updates'] = [{'update_type': 'pr', 'title': '新功能', 'summary': '本周更新'}]
    elif case != 'single':
        raise ValueError(case)
    data['sections'] = [{'id': 'empty', 'name': '空专题', 'items': []},
                        {'id': 'ai', 'name': '模型与厂商', 'items': items}]
    if case == 'full':
        data['sections'].append({'id': 'tech', 'name': '技术', 'items': [story(10), story(11), story(12)]})
    return data


class BriefingMarkupTests(unittest.TestCase):
    def test_empty_edition_has_no_dead_jumps(self):
        html = render_html({'sections': [{'items': []}], 'tldr': ['empty', {'text': 'missing'}]})
        front = html.split('<main>')[1].split('</main>')[0]
        self.assertNotIn('data-open-story=', front)
        self.assertNotIn('class="next-story"', front)
        self.assertNotIn('data-section=', front)

    def test_bad_source_does_not_break_edition(self):
        data = edition('short')
        data['lead_story']['url'] = 'https://[invalid'
        self.assertNotIn('class="quiet-ext"', render_html(data))

    def test_no_empty_topic_or_duplicate_lead_deck(self):
        data = edition('single')
        del data['lead_story']['body']
        html = render_html(data)
        front = html.split('<main>')[1].split('</main>')[0]
        self.assertNotIn('data-tab="empty"', html)
        self.assertNotIn('data-section="empty"', front)
        self.assertNotIn('class="lead-deck"', front)
        self.assertNotIn('class="next-story"', front)
        self.assertNotIn('story-media', front)
        self.assertIn('<p>第1篇的摘要。</p>', front)

    def test_implicit_lead_and_escaped_follow_up(self):
        data = edition('pair')
        items = data['sections'][1]['items']
        items.insert(0, data.pop('lead_story'))
        items[1].update(id='next"&', title='<em>标题</em>', body=['<script>example()</script>'])
        html = render_html(data)
        self.assertIn('class="next-read" data-open-story="next&quot;&amp;">点击阅读', html)
        self.assertIn('&lt;em&gt;标题&lt;/em&gt;', html)
        self.assertNotIn('<script>example()</script>', html)
        self.assertNotIn('class="pick-card ', html)
        self.assertIn('>Read story</button>', render_html(data, 'en'))


@unittest.skipUnless(sync_playwright, 'requires Playwright and headless Chromium')
class BriefingLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True, args=['--mute-audio'])
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.page.set_default_timeout(5000)
        self.addCleanup(self.page.close)
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def show(self, data, width):
        self.page.set_viewport_size({'width': width, 'height': 800})
        self.page.set_content(render_html(data))
        self.page.evaluate('document.fonts.ready')
        self.settle()
        self.assertTrue(self.page.evaluate(
            "() => document.querySelector('.sheet').scrollWidth <= document.querySelector('.sheet').clientWidth"))

    def settle(self):
        # Let layout and ResizeObserver run before measuring the visible pane.
        self.page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))')

    def test_two_story_teaser_and_exact_reader_target(self):
        data = edition('pair')
        follow = data['sections'][1]['items'][0]
        page = self.page
        for width in WIDTHS:
            with self.subTest(width=width):
                self.show(data, width)
                self.assertEqual(page.locator('.lead-prose p').all_text_contents(), data['lead_story']['body'])
                teaser = page.locator('.next-story.teaser')
                title = teaser.locator('.pick-title')
                button = teaser.get_by_role('button', name='点击阅读')
                self.assertTrue(button.is_visible())
                self.assertEqual(title.text_content(), follow['title'])
                self.assertEqual(button.get_attribute('data-open-story'), follow['id'])
                self.assertTrue(title.evaluate("""el => {
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    const box = el.getBoundingClientRect();
                    return Array.from(range.getClientRects()).every(line =>
                        line.left >= box.left - 1 && line.right <= box.right + 1 &&
                        line.top >= box.top - 1 && line.bottom <= box.bottom + 1);
                }"""))
                box = title.bounding_box()
                self.assertLessEqual(box['y'] + box['height'], button.bounding_box()['y'])
                self.assertEqual(page.locator('.quiet-ext').get_attribute('href'), data['lead_story']['url'])
                button.click()
                self.assertTrue(page.locator('#readerBackdrop.open').is_visible())
                self.assertEqual(page.locator('#readerTitle').text_content(), follow['title'])
                self.assertEqual(page.locator('#readerBody p').all_text_contents(), follow['body'])
                self.assertEqual(page.locator('#readerSourceFoot a').get_attribute('href'), follow['url'])
                page.locator('#closeReaderBtn').click()
                page.locator('.index-btn[data-open-story="news-1"]').click()
                self.assertEqual(page.locator('#readerTitle').text_content(), data['lead_story']['title'])
                page.locator('#closeReaderBtn').click()
                page.locator('[data-tab=ai]').click()
                self.assertGreater(page.locator('[data-section=ai] .news-col').bounding_box()['width'],
                                   page.locator('[data-section=ai]').bounding_box()['width'] * .99)
                page.locator('[data-section=ai] .news-col').click()
                self.assertEqual(page.locator('#readerBody p').all_text_contents(), follow['body'])

    def test_resize_full_teaser_and_no_room(self):
        page = self.page
        self.show(edition('short'), 1280)
        self.assertTrue(page.locator('.next-body p').is_visible())
        page.set_viewport_size({'width': 640, 'height': 350})
        page.locator('.next-story.teaser').wait_for(state='visible')
        self.assertFalse(page.locator('.next-body').is_visible())
        page.set_viewport_size({'width': 640, 'height': 100})
        page.locator('.next-story').wait_for(state='hidden')
        self.assertLess(page.locator('.front-index').bounding_box()['y'] -
                        page.locator('.story-meta-row').bounding_box()['y'], 90)
        page.set_viewport_size({'width': 1280, 'height': 800})
        page.locator('.next-body').wait_for(state='visible')

    def test_long_headline_after_return_and_reader_print(self):
        from pypdf import PdfReader

        page = self.page
        data = edition('pair')
        data['title'] = 'Daily' * 30
        section = data['sections'][1]
        section['name'] = 'Topic' * 30
        follow = section['items'][0]
        follow.update(id='__proto__', title='X' * 520 + 'TITLEEND', source_name='',
                      url='https://example.org/' + 'a' * 1600,
                      body=[f'BODY{i}END ' + 'Content ' * 52 for i in range(50)])
        self.show(data, 480)
        page.locator('[data-tab=ai]').click()
        page.locator('[data-tab=front]').click()
        self.settle()
        page.locator('.next-story.teaser .next-read').click()
        self.assertEqual(page.locator('#readerTitle').text_content(), follow['title'])
        self.assertTrue(page.locator('#readerScroll').evaluate('el => el.scrollWidth <= el.clientWidth'))
        source = page.locator('#readerSourceFoot a')
        self.assertEqual(source.get_attribute('href'), follow['url'])
        self.assertEqual(source.get_attribute('target'), '_blank')
        self.assertEqual(set(source.get_attribute('rel').split()), {'noopener', 'noreferrer'})
        pdf = PdfReader(io.BytesIO(page.pdf(format='A4')))
        text = ''.join(''.join(sheet.extract_text().split()) for sheet in pdf.pages)
        self.assertIn('TITLEEND', text)
        self.assertEqual(re.findall(r'BODY(\d+)END', text), [str(i) for i in range(50)])

    def test_directory_cards_keep_natural_height(self):
        data = edition('full')
        data['sections'][1]['items'][0]['title'] = '长标题' * 70
        self.show(data, 1280)
        gaps = self.page.locator('.dir-card').evaluate_all("""cards => cards.map(card =>
            card.getBoundingClientRect().bottom - card.lastElementChild.getBoundingClientRect().bottom)""")
        self.assertLess(max(gaps), 20)

    def test_single_and_missing_media(self):
        for width in WIDTHS:
            with self.subTest(width=width):
                self.show(edition('single'), width)
                page = self.page
                self.assertEqual(page.locator('.lead-column').bounding_box()['width'],
                                 page.locator('.front-page').bounding_box()['width'])
                self.assertEqual(page.locator('[data-tab=empty], .front-page .story-media').count(), 0)
                self.show(edition('missing'), width)
                page.locator('[data-tab=ai]').click()
                page.locator('.sec-feat-figure.hidden').wait_for(state='attached')
                self.assertFalse(page.locator('.sec-feat-media').is_visible())
                self.assertGreaterEqual(page.locator('.sec-feat-copy').bounding_box()['width'],
                                        page.locator('.sec-feature').bounding_box()['width'] - 42)

    def test_full_edition_navigation_and_search(self):
        page = self.page
        self.show(edition('full'), 900)
        page.locator('.dir-card[data-jump-tab=ai]').click()
        self.settle()
        self.assertTrue(page.locator('.sec-feat-figure img').is_visible())
        columns = page.locator('[data-section=ai] .news-col').evaluate_all(
            'cards => new Set(cards.map(card => card.offsetLeft)).size')
        self.assertEqual(columns, 2)
        page.locator('#searchInput').fill('报道8第1段')
        match = page.locator('#searchResultsGrid .news-col')
        self.assertEqual(match.get_attribute('data-story-id'), 'news-8')
        self.assertEqual(match.bounding_box()['width'], page.locator('#searchResultsGrid').bounding_box()['width'])
        page.locator('#clearSearchBtn').click()
        self.assertTrue(page.locator('[data-section=ai]').is_visible())

    def test_topic_columns_and_card_whitespace(self):
        for width in WIDTHS:
            for case, count, columns in [('uneven', 6, 3), ('full', 7, 3), ('four', 4, 2)]:
                with self.subTest(width=width, case=case):
                    data = edition('full' if case == 'four' else case)
                    items = data['sections'][1]['items']
                    del items[count + 1:]
                    self.show(data, width)
                    self.page.locator('[data-tab=ai]').click()
                    self.settle()
                    cards = self.page.locator('[data-section=ai] .news-col')
                    self.assertEqual(cards.locator('.col-excerpt').all_text_contents(),
                                     [item['summary'] for item in items[1:]])
                    geometry = cards.evaluate_all("""cards => cards.map(card => {
                        const p = card.querySelector('.col-excerpt');
                        const range = document.createRange();
                        range.selectNodeContents(p);
                        const rect = card.getBoundingClientRect();
                        return [rect.left, rect.right, rect.bottom, rect.top,
                                p.getBoundingClientRect().bottom - range.getBoundingClientRect().bottom];
                    })""")
                    bottoms = {}
                    for left, right, bottom, top, gap in geometry:
                        self.assertLess(gap, 12)
                        self.assertGreaterEqual(top, bottoms.get(left, 0))
                        self.assertLessEqual(right, width)
                        bottoms[left] = bottom
                    self.assertEqual(len(bottoms), columns if width == 1280 else 1)
                    grid = self.page.locator('[data-section=ai] .broadsheet-grid').bounding_box()
                    self.assertAlmostEqual(geometry[-1][1], grid['x'] + grid['width'], delta=1)
