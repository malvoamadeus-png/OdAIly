from packages.hyperliquid_news.copy import format_news, normalize_display_numbers, writer_material
from packages.hyperliquid_news.naming import naming_fact
from packages.x_processing.models import DraftBrief

A = '0x1f250df59a777d61cb8bd043c12970f3afe4f925'
NOW = 1794982635374


def named_event():
    return {'addresses': [A], 'coin': 'BTC', 'kinds': ['highlighted_address_action'], 'observed_ms': NOW,
        'evidence': {'highlights': ['historical_loss'],
            'previous_position': {'size': '1838.94197', 'mark': '64735', 'notional': '119043908'},
            'position': {'size': '1915.98618', 'mark': '64640', 'notional': '123849346'},
            'history': {'official_account_loss': {'windows': {'allTime': {'pnl': '-35435743'}}},
                        'official_account_total_pnl': {'pnl': '-35435743', 'observed_ms': NOW-200,
                            'source': 'hyperliquid_portfolio', 'scope': 'perpAllTime_including_unrealized'}},
            'address_names': {A: 'BTC爆赚交易员0x1f'},
            'address_name_evidence': {A: {'current_name': 'BTC爆赚交易员0x1f', 'kind': 'stable',
                'checked_ms': NOW-1000, 'evidence': {'selected_dimension': 'asset_profit'},
                'coverage': {'dimensions': [{'evidence_id': 'asset_profit', 'available': True,
                    'data': {'BTC': {'closed_pnl_less_fees': '6290598.58',
                        'first_observed_fill_ms': NOW-86400000, 'last_observed_fill_ms': NOW-2000}}}]}}}}}


def test_named_account_event_has_one_action_and_separate_scoped_evidence():
    draft = DraftBrief(title='总亏损约3544万美元，某地址增持约498万美元BTC多单',
        content='2026年11月18日13:42至14:17，某地址增持77.04枚BTC多单，净增持价值约498万美元；当前持有1915.99枚BTC多单，持仓价值约1.24亿美元。其合约账户累计亏损约3544万美元。')
    result = format_news(draft, named_event())
    assert result.title == 'BTC爆赚交易员0x1f增持约498万美元BTC多单'
    assert '77.04 枚 BTC' in result.content
    assert result.content.count('增持') == 2  # action plus its net value in the same sentence
    assert '不含资金费' not in result.content
    assert writer_material(named_event())['facts']['address_identity']['evidence']['net_profit_usd'] == '6290598.58'
    assert result.content.count('亏损') == 1
    assert result.content.endswith('地址：'+A+'；总盈亏：亏损约3,544万美元')


def test_future_and_other_asset_name_evidence_not_used():
    event = named_event()
    row = event['evidence']['address_name_evidence'][A]
    row['checked_ms'] = NOW + 1
    assert naming_fact(row, event) is None
    row['checked_ms'] = NOW - 1
    row['current_name'] = 'ETH爆赚交易员0x1f'
    assert naming_fact(row, event) is None


def test_quantity_precision_does_not_drop_decimal_zero():
    assert normalize_display_numbers('77.04 枚 BTC，1915.99 枚 BTC，1.234 枚 ETH') == '77.04 枚 BTC，1,915.99 枚 BTC，1.23 枚 ETH'
    assert normalize_display_numbers('ETH空单从635.2532枚增至4021.8735枚', default_coin='ETH') == 'ETH空单从635.25枚增至4,021.87枚'


def test_named_asset_win_rate_title_does_not_repeat_feature():
    event = named_event()
    e = event['evidence']
    e['highlights'] = ['asset_high_win_rate']
    e['history']['assets'] = {'BTC': {'win_rate': '0.8', 'rounds': 10}}
    e['address_names'][A] = '近期BTC高胜率交易员0x1f'
    row = e['address_name_evidence'][A]
    row['current_name'] = e['address_names'][A]
    row['evidence']['selected_dimension'] = 'asset_win_rate'
    row['coverage']['dimensions'] = [{'evidence_id': 'asset_win_rate', 'available': True,
        'data': {'BTC': {'win_rate': '0.8', 'rounds': 10, 'window_start_ms': NOW-86400000, 'window_end_ms': NOW-2000}}}]
    result = format_news(DraftBrief(title='某地址增持BTC多单', content='某地址增持约498万美元BTC多单，近期BTC胜率80%。'), event)
    assert result.title.startswith('近期BTC高胜率交易员0x1f增持')
    assert result.content.count('胜率80%') == 1


def test_unavailable_or_cleared_name_uses_plain_subject_without_old_prefix():
    event = named_event()
    event['evidence']['address_names'] = {}
    event['evidence']['address_name_evidence'] = {}
    result = format_news(DraftBrief(title='总亏损约3544万美元，某地址增持约498万美元BTC多单',
        content='某地址增持77.04枚BTC多单，净增持价值约498万美元。其合约账户累计亏损约3544万美元。'), event)
    assert result.title == '某地址增持约498万美元BTC多单'
    assert result.content.count('亏损') == 1


def test_manual_note_replaces_subject_in_title_and_body_without_ai_evidence():
    event = named_event()
    event['evidence']['address_names'] = {A: 'AguilaTrades'}
    event['evidence']['address_notes'] = {A: ''}
    event['evidence']['address_name_evidence'] = {}
    draft = DraftBrief(
        title='总亏损约2903万美元，某地址增持约1,651万美元BTC空单',
        content='某地址合约账户（AguilaTrades）累计亏损约2,903万美元，窗口内增持约1,651万美元 BTC 空单。',
    )
    result = format_news(draft, event)
    assert result.title == 'AguilaTrades增持约498万美元BTC多单'
    assert result.content.startswith('Odaily星球日报讯 据Odaily监测，AguilaTrades合约账户累计亏损约2,903万美元')
    assert '某地址' not in result.content
    assert '（AguilaTrades）' not in result.content
    assert 'BTC交易净盈利' not in result.content
    assert result.content.endswith('地址：' + A + '；总盈亏：亏损约3,544万美元')


def test_clearance_keeps_verified_multi_day_story_and_deduplicates_fills(tmp_path):
    from packages.hyperliquid_news.models import Candidate
    from packages.hyperliquid_news.store import NewsStore
    from packages.hyperliquid_news.story import DAY_MS

    def position(size):
        return {'size': str(size), 'mark': '59500', 'notional': str(abs(size) * 59500)}

    def prior(key, start, previous, current, loss, fills, sides, sequence=()):
        return Candidate(key=key, coin='BTC', addresses=(A,), kinds=('highlighted_address_action',),
             observed_ms=start+100, evidence={'previous_position': position(previous), 'position': position(current) if current else None,
                'actions': {'first_fill_ms': start, 'last_fill_ms': start+90, 'ordinary_closed_pnl': loss,
                            'fill_keys': fills, **sides, 'execution_sequence': [{'action': leg} for leg in sequence]}})

    original = prior('close-long', NOW-3*DAY_MS, 2440, 0, '-3336937.378834',
                     ['a', 'b', 'c'], {'close_long_quantity': '2375.79'})
    duplicate = prior('close-long-duplicate', NOW-3*DAY_MS+10, 1950, 0, '-2000000',
                      ['b', 'c'], {'close_long_quantity': '1950'})
    reversal = prior('flip-short', NOW-DAY_MS, -1500, 1250, '-937724.942590',
                     ['d', 'e'], {'close_short_quantity': '1500'}, ['close_short', 'open_long'])
    store = NewsStore(tmp_path / 'story.sqlite')
    store.initialize()
    store.discover(A, source={'kind': 'fixture'}, now_ms=NOW-4*DAY_MS)
    store.save_global('story-fixtures', {}, [original, duplicate, reversal])
    store.save_address_note(A, 'AguilaTrades', updated_by='editor')
    event = {'addresses': [A], 'coin': 'BTC', 'kinds': ['highlighted_address_action'], 'observed_ms': NOW,
             'evidence': {'position': None, 'previous_position': position(418), 'highlights': ['historical_loss'],
                          'actions': {'first_fill_ms': NOW-100, 'last_fill_ms': NOW-50, 'close_long_notional': '23270000'}}}
    event = store.with_address_notes(event, include_trade_story=True)
    facts = writer_material(event)['facts']
    story = facts['recent_trade_story']
    assert len(story['actions']) == 2
    assert story['opposite_side_closing_losses']['combined_pnl_usd'] == '-4274662.321424'
    assert [row['pnl_usd'] for row in story['opposite_side_closing_losses']['closes']] == ['-3336937.378834', '-937724.942590']
    assert story['actions'][1]['execution_order'] == ['close_short', 'open_long']
    assert facts['net_position_change']['estimated_value_display'] == '约2,487万美元'
    assert 'actions' not in facts
    draft = DraftBrief(title='某地址多空两次平仓亏约427万美元，今晨再清仓BTC多单',
                       content='某地址今晨清掉剩余价值约2487万美元的BTC多单。此前先亏损平多，随后亏损平空，随即再次做多。')
    final = format_news(draft, event)
    assert final.title == 'AguilaTrades多空两次平仓亏约427万美元，今晨再清仓BTC多单'
    assert '2,487万美元' in final.content
    assert '约334万美元' in final.content and '约94万美元' in final.content
    assert '随即转做多' in final.content
    assert '2,327万美元' not in final.content
    formatted_again = format_news(final, event)
    assert formatted_again.title == final.title
    assert formatted_again.content.count('亏损约334万美元') == 1
    assert formatted_again.content.count('亏损约94万美元') == 1


def test_snapshot_scenario_gets_prior_trades_without_reusing_the_current_window():
    from packages.hyperliquid_news.story import with_recent_trade_story

    def trade(start, end):
        return {'evidence': {
            'actions': {'first_fill_ms': start, 'last_fill_ms': end},
            'previous_position': {'size': '400', 'mark': '60000', 'notional': '24000000'},
            'position': {'size': '500', 'mark': '60000', 'notional': '30000000'},
        }}

    class Store:
        def candidates_for_address(self, address, *, coin, since_ms, before_ms, limit):
            assert address == A and coin == 'BTC' and limit == 50
            assert before_ms == NOW
            return [trade(NOW - 55, NOW - 40), trade(NOW - 350, NOW - 300)]

    event = {'addresses': [A], 'coin': 'BTC', 'kinds': ['large_loss'], 'observed_ms': NOW,
             'evidence': {'news_change': {'previous_observed_ms': NOW - 100}}}
    enriched = with_recent_trade_story(Store(), event)
    recent = enriched['evidence']['recent_trade_story']['actions']
    assert [action['last_fill_ms'] for action in recent] == [NOW - 300]
    assert 'recent_trade_story' not in event['evidence']
