from __future__ import annotations

import json

from packages.common.storage import connect_sqlite
from packages.hyperliquid_news.copy import format_news
from packages.hyperliquid_news.naming import NamingStore, NamingWorker, REVIEW_MS, build_profile, parse_result
from packages.hyperliquid_news.store import NewsStore
from packages.x_processing.models import DraftBrief

A = "0x1234567890abcdef1234567890abcdef12345678"
B = "0xabcd567890abcdef1234567890abcdef12345678"
T = 1_800_000_000_000


def setup(tmp_path):
    path = tmp_path / "naming.sqlite"
    store = NewsStore(path)
    store.initialize()
    store.discover(A, source={"kind": "test"}, now_ms=T, limit=None)
    store.discover(B, source={"kind": "test"}, now_ms=T, limit=None)
    return store, NamingStore(path)


def test_legacy_manual_note_migrates_locked_and_empty_edit_wins_inflight(tmp_path):
    store, names = setup(tmp_path)
    store.save_global("address_note:" + A, {"address": A, "note": "Wintermute做市"}, [])
    names.initialize()
    assert names.get(A)["manual_locked"] is True
    assert names.get(A)["current_name"] == "Wintermute做市"
    claim = names.claim_due(now_ms=T, limit=2)
    assert [row["address"] for row in claim] == [B]
    names.set_manual(B, "", updated_by="editor@example.com")
    result = {"name": "0xabcd优质交易者", "kind": "stable", "reason": "证据", "selected_dimension": "d", "evidence_refs": ["d"],
              "coverage": {"dimensions": [{"evidence_id": "d", "available": True}]}}
    assert names.save_result(B, token=claim[0]["claim_token"], result=result, now_ms=T, model="gpt-6-luna") is False
    assert names.get(B)["manual_locked"] is True
    assert names.get(B)["current_name"] is None


def test_due_worker_reviews_future_addresses_and_uses_safe_prefix_without_state(tmp_path):
    store, names = setup(tmp_path)
    report = NamingWorker(store, names, batch_size=4).run_once(now_ms=T)
    assert report["saved"] == 2
    assert names.get(A)["current_name"] is None
    assert names.get(A)["display_name"] == "0x12地址"
    assert names.get(B)["current_name"] is None
    assert names.get(B)["display_name"] == "0xab地址"
    assert store.metadata("address_note:" + A, {}) == {}
    assert names.claim_due(now_ms=T + REVIEW_MS - 1, limit=10) == []
    assert len(names.claim_due(now_ms=T + REVIEW_MS, limit=10)) == 2


def test_profile_uses_latest_cross_table_position_including_flat_snapshot_and_compact_history(tmp_path):
    store, names = setup(tmp_path)
    with connect_sqlite(store.path) as conn:
        conn.execute("INSERT INTO hl_news_normal_state VALUES(?,?,?,?,?)", (A, T, json.dumps({"observed_ms": T, "positions": {"xyz:BRENTOIL": {"size": "3"}}}),
                     json.dumps({"assets": {"xyz:BRENTOIL": {"rounds": 8, "win_rate": "0.75", "closed_pnl_less_fees": "900", "start_ms": T-100, "end_ms": T}}, "first_observed_fill_ms": T-200, "last_observed_fill_ms": T}), "{}"))
        conn.execute("INSERT INTO hl_news_state VALUES(?,?,?,?,?)", (A, T + 1, json.dumps({"observed_ms": T+1, "positions": {}}), "{}", "{}"))
    profile = build_profile(store, A, now_ms=T+2)
    assert profile["positions"] == {}
    assert len(json.dumps(profile)) < 8000
    assert {d["evidence_id"] for d in profile["dimensions"]} >= {"asset_profit", "asset_win_rate", "current_positions", "account_performance", "recent_actions", "holding_duration", "global_rank"}
    asset_dimension = next(d for d in profile["dimensions"] if d["evidence_id"] == "asset_profit")
    assert asset_dimension["window_start_ms"] == T-200 and asset_dimension["window_end_ms"] == T


def test_position_name_expires_on_reversal_and_auto_note_is_removed(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    with connect_sqlite(store.path) as conn:
        conn.execute("INSERT INTO hl_news_normal_state VALUES(?,?,?,?,?)", (A, T, json.dumps({"observed_ms": T, "positions": {"xyz:BRENTOIL": {"size": "2"}}}), "{}", "{}"))
    claim = names.claim_due(now_ms=T, limit=1)[0]
    result = {"name": "原油多头0x12", "kind": "position", "coin": "xyz:BRENTOIL", "side": "long", "reason": "当前持仓", "selected_dimension": "current_positions", "evidence_refs": ["current_positions"],
              "coverage": {"dimensions": [{"evidence_id": "current_positions", "key": "current_positions", "available": True}]}}
    assert names.save_result(A, token=claim["claim_token"], result=result, now_ms=T, model="gpt-6-luna")
    assert store.metadata("address_note:" + A, {})["origin"] == "auto"
    store.commit_observation(address=A, now_ms=T+10, state={"observed_ms": T+10, "positions": {}}, history={}, coverage={}, fills=[], candidates=[], state_table="hl_news_normal_state")
    assert names.get(A)["status"] == "expired"
    assert store.metadata("address_note:" + A, {}) == {}


def test_invalid_name_output_and_final_copy_replacement_preserve_footer_and_amount():
    try:
        parse_result('{"name":"交易达人","kind":"position","coin":null,"side":null,"selected_dimension":"x","evidence_refs":["x"]}', A)
    except ValueError:
        pass
    else:
        raise AssertionError("name without exact address prefix must be rejected")
    event = {"addresses": [A], "coin": "xyz:BRENTOIL", "kinds": ["large_position"], "evidence": {"address_names": {A: "原油多头0x12"}}}
    draft = DraftBrief(title="某地址持有原油多仓", content="某地址持有价值100万美元原油多仓。")
    result = format_news(draft, event)
    assert "原油多头0x12" in result.title and "原油多头0x12" in result.content
    assert "100万美元" in result.content and result.content.endswith("地址：" + A)


def test_inflight_position_claim_is_rejected_after_account_snapshot_reverses(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    with connect_sqlite(store.path) as conn:
        conn.execute("INSERT INTO hl_news_normal_state VALUES(?,?,?,?,?)", (A, T, json.dumps({"observed_ms": T, "positions": {"xyz:BRENTOIL": {"size": "2"}}}), "{}", "{}"))
    claim = names.claim_due(now_ms=T, limit=1)[0]
    with connect_sqlite(store.path) as conn:
        conn.execute("INSERT INTO hl_news_state VALUES(?,?,?,?,?)", (A, T+5, json.dumps({"observed_ms": T+5, "positions": {"xyz:BRENTOIL": {"size": "-2"}}}), "{}", "{}"))
    result = {"name": "原油多头0x12", "kind": "position", "coin": "xyz:BRENTOIL", "side": "long", "reason": "当前持仓", "selected_dimension": "current_positions", "evidence_refs": ["current_positions"],
              "coverage": {"dimensions": [{"evidence_id": "current_positions", "key": "current_positions", "available": True}]}}
    assert not names.save_result(A, token=claim["claim_token"], result=result, now_ms=T+6, model="gpt-6-luna")


def test_automatic_name_is_used_once_in_namespace_and_details_are_read_only(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    claim = names.claim_due(now_ms=T, limit=1)[0]
    result = {"name": "近期BTC高胜率交易员0x12", "kind": "stable", "reason": "近期窗口", "selected_dimension": "asset_win_rate", "evidence_refs": ["asset_win_rate"],
              "coverage": {"dimensions": [{"evidence_id": "asset_win_rate", "label": "胜率", "available": True, "data": {"BTC": {"rounds": 12, "win_rate": "0.8", "completed_round_net_pnl": "500000", "window_start_ms": T-100, "window_end_ms": T-1}}}]}}
    assert names.save_result(A, token=claim["claim_token"], result=result, now_ms=T, model="gpt-6-luna")
    event = {"addresses": [A], "coin": "xyz:BRENTOIL", "kinds": [], "observed_ms": T, "evidence": {"position": {"size": "1"}, "address_names": {}}}
    event = store.with_address_notes(event)
    assert event["evidence"]["address_names"][A] == "近期BTC高胜率交易员0x12"
    assert event["evidence"]["address_notes"][A] == ""
    older = {**event, 'observed_ms': T-1}
    assert A not in store.with_address_notes(older)['evidence']['address_names']
    from packages.hyperliquid_news.naming import naming_details
    before = names.get(A)
    details = naming_details(store, A, now_ms=T+1)
    assert details["selected_evidence"]["evidence_id"] == "asset_win_rate"
    assert names.get(A)["checked_ms"] == before["checked_ms"]


def test_manual_empty_note_stays_locked_across_repeated_initialization(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    names.set_manual(A, "", updated_by="editor@example.com")
    names.initialize()
    assert names.get(A)["manual_locked"] is True
    assert names.get(A)["current_name"] is None
    assert all(row["address"] != A for row in names.claim_due(now_ms=T, limit=10))


def test_ai_success_path_validates_evidence_and_appends_prefix():
    class Client:
        def generate_text(self, *, model, prompt, text_format, reasoning_effort):
            assert model == "gpt-6-luna"
            assert "不能把小额盈利写成爆赚" in prompt
            return json.dumps({"name": "近期BTC高胜率交易员", "kind": "stable", "coin": None, "side": None,
                "reason": "12轮中胜率80%", "selected_dimension": "asset_win_rate", "evidence_refs": ["asset_win_rate"]}, ensure_ascii=False)
    import tempfile
    from pathlib import Path
    path = Path(tempfile.mkdtemp()) / "ai.sqlite"
    store = NewsStore(path); store.initialize(); store.discover(A, source={"kind": "test"}, now_ms=T, limit=None)
    names = NamingStore(path); names.initialize()
    with connect_sqlite(path) as conn:
        conn.execute("INSERT INTO hl_news_normal_state VALUES(?,?,?,?,?)", (A, T, json.dumps({"observed_ms": T, "positions": {}}),
            json.dumps({"assets": {"BTC": {"rounds": 12, "win_rate": "0.8", "closed_pnl_less_fees": "3000000",
                                           "completed_round_net_pnl": "500000"}},
                        "first_observed_fill_ms": T-1000, "last_observed_fill_ms": T}), "{}"))
    report = NamingWorker(store, names, ai_client=Client(), batch_size=1).run_once(now_ms=T)
    assert report["saved"] == 1
    assert names.get(A)["current_name"] == "近期BTC高胜率交易员0x12"


def test_profit_name_and_writer_use_the_same_verified_short_story(tmp_path):
    from packages.hyperliquid_news.copy import writer_material
    from packages.hyperliquid_news.history import summarize
    from packages.hyperliquid_news.models import Candidate
    from test_hyperliquid_news import fill

    class Client:
        def generate_text(self, **unused):
            return json.dumps({"name": "ETH爆赚交易员", "kind": "stable", "coin": "ETH", "side": None,
                               "reason": "ETH已实现盈利", "selected_dimension": "asset_profit",
                               "evidence_refs": ["asset_profit"]})

    store, names = setup(tmp_path)
    rows = [
        fill(1, before='-13902', size='13835', side='B', pnl='10182891',
             px='1821.73', stamp=T-120000, coin='ETH', fee='2244'),
    ]
    snapshot = Candidate(key='earlier-eth', addresses=(A,), coin='ETH', observed_ms=T-180000,
                         kinds=('large_position_action',),
                         evidence={'previous_snapshot_ms': T-240000,
                                   'previous_position': {'size': '-16214', 'mark': '2183.7', 'notional': '35407744',
                                                         'unrealized_pnl': '6064985'}})
    previous_btc = Candidate(key='earlier-btc', addresses=(A,), coin='BTC', observed_ms=T-40,
        kinds=('highlighted_address_action',),
        evidence={'previous_position': {'size': '-506', 'mark': '60000', 'notional': '30360000'},
                  'position': {'size': '-461', 'mark': '60444.44', 'notional': '27864887'},
                  'actions': {'first_fill_ms': T-60, 'last_fill_ms': T-45, 'close_short_quantity': '45',
                              'fill_keys': ['previous-btc']}})
    store.commit_observation(address=A, now_ms=T, state={'observed_ms': T, 'positions': {}, 'history_last_queried_ms': T},
                             history=summarize(rows, start_ms=T-120000, end_ms=T), coverage={},
                             fills=rows, candidates=[snapshot, previous_btc], state_table='hl_news_normal_state')
    store.compact_fills(A, cutoff_ms=T)
    store.compact_fills(A, cutoff_ms=T)
    assert store.archived_episodes(A, 'ETH', T-120000, T)[1]
    report = NamingWorker(store, names, ai_client=Client(), batch_size=2).run_once(now_ms=T)
    assert report['saved'] == 2
    assert names.get(A)['current_name'] == 'ETH做空爆赚千万美元的交易员0x12'
    assert names.get(A)['side'] is None

    event = store.with_address_notes({'addresses': [A], 'coin': 'BTC', 'observed_ms': T+10,
        'kinds': ['highlighted_address_action'],
        'evidence': {'previous_position': {'size': '-461', 'mark': '59740', 'notional': '27540140'},
                     'position': {'size': '-402', 'mark': '59740', 'notional': '24015480'}}}, include_trade_story=True)
    facts = writer_material(event)['facts']
    identity = facts['address_identity']
    assert identity['title'] == 'ETH做空爆赚千万美元0x12'
    proof = identity['evidence']['profit_story']
    assert proof['side'] == 'short' and proof['net_profit_usd'] == '10180647'
    assert proof['close_average_usd'] == '1,822'
    assert proof['earlier_position_snapshot']['position_value_usd'] == '35407744'
    assert 'first_open_time' not in proof and 'holding_duration_minutes' not in proof
    assert facts['recent_trade_story']['actions'][0]['net_change']['side'] == '空单'
    assert facts['recent_trade_story']['previous_same_side_reduction']['reduction_value_usd'] == '2719999.80'
    assert facts['recent_trade_story']['previous_same_side_reduction']['reduction_value_usd_display'] == '约272万美元'
    final = format_news(DraftBrief(title='ETH做空爆赚千万美元的某地址再减持约352万美元BTC空单',
        content='某地址早前减持BTC空单，今晨继续减仓，仍持有价值约2402万美元的BTC空单。10月底，他已持有约3541万美元ETH空单。'), event)
    assert final.title.startswith('ETH做空爆赚千万美元0x12再减持')
    assert final.title.count('ETH做空爆赚千万美元') == 1
    assert final.content.startswith('Odaily星球日报讯 据Odaily监测，ETH做空爆赚千万美元的交易员0x12')
    assert '观察到的' not in final.content
    assert '约272万美元' in final.content and '约1,018万美元' in final.content
    assert '1,822 美元' in final.content


def test_real_asset_field_names_stale_positions_and_zero_rounds(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    with connect_sqlite(store.path) as conn:
        conn.execute("INSERT INTO hl_news_normal_state VALUES(?,?,?,?,?)", (A, T, json.dumps({"observed_ms": T, "positions": {"BTC": {"size": "2"}}}),
            json.dumps({"start_ms": T-2000, "end_ms": T, "assets": {"BTC": {"rounds": 0, "win_rate": None,
                "first_observed_fill_ms": T-1000, "last_observed_fill_ms": T, "closed_pnl_less_fees": "900"}}}), "{}"))
    dims = {d['key']: d for d in build_profile(store, A, now_ms=T+2*86400000)['dimensions']}
    assert dims['asset_profit']['data']['BTC']['first_observed_fill_ms'] == T-1000
    assert not dims['asset_win_rate']['available']
    assert not dims['current_positions']['available']
    assert dims['current_positions']['data'] == {}


def test_position_reply_requeues_after_concurrent_reversal(tmp_path):
    store, names = setup(tmp_path)
    class ReversingClient:
        def generate_text(self, **kwargs):
            store.commit_observation(address=A, now_ms=T+1, state={'observed_ms': T+1, 'positions': {'BTC': {'size': '-1'}}},
                history={}, coverage={}, fills=[], candidates=[], state_table='hl_news_state')
            return json.dumps({'name': 'BTC大多头', 'kind': 'position', 'coin': 'BTC', 'side': 'long', 'reason': '持仓',
                'selected_dimension': 'current_positions', 'evidence_refs': ['current_positions']})
    store.commit_observation(address=A, now_ms=T, state={'observed_ms': T, 'positions': {'BTC': {'size': '1'}}},
        history={}, coverage={}, fills=[], candidates=[], state_table='hl_news_normal_state')
    NamingWorker(store, names, ai_client=ReversingClient(), batch_size=1).run_once(now_ms=T+2)
    assert names.get(A)['current_name'] is None
    assert names.get(A)['inflight_token'] is None
    assert any(r['address'] == A for r in names.claim_due(now_ms=T+3))


def test_naming_cli_once_initializes_temporary_store(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from packages.hyperliquid_news import commands
    from packages.common import config
    from packages.x_processing import ai_client
    monkeypatch.setattr(commands, 'load_hyperliquid_storage_path', lambda: tmp_path/'cli.sqlite')
    monkeypatch.setattr(commands, 'load_storage_settings', lambda: SimpleNamespace(sqlite_path=tmp_path/'main.sqlite'))
    monkeypatch.setattr(config, 'load_x_processing_settings', lambda: SimpleNamespace(openai_api_key='test',
        openai_base_url='https://example.invalid/v1', openai_api_style='responses', writer_request_timeout_seconds=1,
        retry=SimpleNamespace(max_attempts=1, backoff_seconds=0)))
    monkeypatch.setattr(ai_client, 'OpenAIResponsesClient', lambda **kwargs: object())
    assert commands.run_command(SimpleNamespace(hyperliquid_action='run-naming', once=True, batch_size=4, interval_seconds=30)) == 0


def test_hyperliquid_init_and_status_use_postgres_without_sqlite_pipeline(monkeypatch, tmp_path, capsys):
    from types import SimpleNamespace
    from packages.hyperliquid_news import commands

    class FakeRepository:
        def init_schema(self):
            calls.append('init_schema')

        def seed_prompt_templates(self, *, root_dir):
            calls.append(('seed_prompt_templates', root_dir))

    class FakeStore:
        backend = 'postgres'

        def initialize(self):
            calls.append('store_initialize')

    calls = []
    monkeypatch.setattr(commands, 'load_hyperliquid_storage_path', lambda: tmp_path / 'hl.sqlite')
    monkeypatch.setattr(commands, 'load_storage_settings', lambda: SimpleNamespace(backend='postgres', sqlite_path=tmp_path / 'main.sqlite'))
    monkeypatch.setattr(commands, 'create_news_store', lambda _path: FakeStore())
    monkeypatch.setattr('packages.x_processing.repository.create_x_processing_repository', lambda _url: FakeRepository())
    monkeypatch.setattr(commands, 'get_paths', lambda: SimpleNamespace(root_dir=tmp_path))
    assert commands.run_command(SimpleNamespace(hyperliquid_action='init')) == 0
    assert calls == ['init_schema', ('seed_prompt_templates', tmp_path), 'store_initialize']

    monkeypatch.setattr('packages.hyperliquid_news.dashboard.dashboard', lambda _store, **kwargs: calls.append(kwargs) or {'initialized': True})
    assert commands.run_command(SimpleNamespace(hyperliquid_action='status', page=0)) == 0
    assert calls[-1] == {'pipeline_database_path': None, 'page': 0}
    assert '"initialized": true' in capsys.readouterr().out


def test_duplicate_feature_and_prefix_extend_actual_address_suffix(tmp_path):
    store, names = setup(tmp_path)
    other = A[:4]+'f'+A[5:]
    store.discover(other, source={'kind':'test'}, now_ms=T, limit=None)
    names.initialize()
    result = {'name':'BTC爆赚交易员0x12', 'kind':'stable', 'selected_dimension':'asset_profit', 'evidence_refs':['asset_profit'],
        'coverage':{'dimensions':[{'evidence_id':'asset_profit','available':True}]}}
    claims={r['address']:r for r in names.claim_due(now_ms=T,limit=10)}
    for address in (A,other):
        assert names.save_result(address,token=claims[address]['claim_token'],result=result,now_ms=T,model='gpt-6-luna')
    assert names.get(A)['current_name'] != names.get(other)['current_name']
    assert names.get(other)['current_name'].endswith(other[:5])


def test_invalid_model_reply_is_repaired_once_with_same_model(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    class Client:
        calls=0
        def generate_text(self, **kwargs):
            self.calls+=1
            assert kwargs['model']=='gpt-6-luna'
            value={'name':'暂无特征','kind':'stable','coin':None,'side':None,'reason':'缺少特长','evidence_refs':['address_prefix']}
            if self.calls==2: value['selected_dimension']='address_prefix'
            return json.dumps(value)
    client=Client()
    profile=build_profile(store,A,now_ms=T)
    result=NamingWorker(store,names,ai_client=client)._choose(profile,A)
    assert result['name'] is None
    assert client.calls==2


def test_manual_note_completely_replaces_existing_ai_name_and_clears_details(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    claim = names.claim_due(now_ms=T, limit=1)[0]
    ai_result = {
        "name": "近期BTC高胜率交易员0x12",
        "kind": "stable",
        "reason": "近期窗口胜率80%",
        "selected_dimension": "asset_win_rate",
        "evidence_refs": ["asset_win_rate"],
        "coverage": {"dimensions": [{"evidence_id": "asset_win_rate", "label": "胜率", "available": True,
            "data": {"BTC": {"rounds": 12, "win_rate": "0.8", "window_start_ms": T - 100, "window_end_ms": T - 1}}}]},
    }
    assert names.save_result(A, token=claim["claim_token"], result=ai_result, now_ms=T, model="gpt-6-luna")
    store.save_address_note(A, "AguilaTrades", updated_by="editor@example.com")
    row = names.get(A)
    assert row["manual_locked"] is True
    assert row["current_name"] == "AguilaTrades"
    assert row["model"] is None
    assert row["checked_ms"] == 0
    assert row["evidence"] == {}
    assert row["reason"] == "人工备注，程序不覆盖"

    from packages.hyperliquid_news.naming import naming_details
    details = naming_details(store, A, now_ms=T + 10)
    assert details["selected_evidence"] is None
    assert details["dimensions"] == []
    assert details["reason"] == "人工备注，程序不覆盖"

    event = {
        "addresses": [A],
        "coin": "BTC",
        "kinds": ["highlighted_address_action"],
        "observed_ms": T + 10,
        "evidence": {
            "highlights": ["historical_loss"],
            "previous_position": {"size": "0", "mark": "60000", "notional": "0"},
            "position": {"size": "-275.41", "mark": "60000", "notional": "16524600"},
            "actions": {"open_short_notional": "16524600"},
            "history": {},
        },
    }
    enriched = store.with_address_notes(event)
    assert enriched["evidence"]["address_names"] == {A: "AguilaTrades"}
    assert enriched["evidence"]["address_notes"] == {A: ""}
    assert enriched["evidence"]["address_name_evidence"] == {}

    final = format_news(
        DraftBrief(
            title="某地址增持约1,651万美元BTC空单",
            content="2026年11月24日23:08至23:12，某地址开立价值约1,652万美元的BTC空单。",
        ),
        enriched,
    )
    assert final.title.startswith("AguilaTrades")
    assert "2026 年 11 月 24 日 23:08 至 23:12，AguilaTrades开立" in final.content
    assert "胜率" not in final.content
    assert "某地址" not in final.title and "某地址" not in final.content


def test_total_loss_over_10m_names_top_dumb_money_directly_and_formats_liquidation_copy(tmp_path):
    store, names = setup(tmp_path)
    C = "0x9999567890abcdef1234567890abcdef12345678"
    store.discover(C, source={"kind": "test"}, now_ms=T, limit=None)
    names.initialize()
    names.set_manual(C, "自定义锁定名称", updated_by="editor@example.com")

    # Address A: -16.7M in account_performance metadata (between 10M and 20M, no hl_news_state row).
    store.save_global(
        "account_performance:" + A,
        {
            "source": "hyperliquid_portfolio",
            "fetched_ms": T,
            "windows": {"allTime": {"pnl": "-16707753.59", "observed_ms": T - 1000}},
        },
        [],
    )
    # Address B: exactly -10M does not exceed 10M, so it still goes to AI.
    store.save_global(
        "account_performance:" + B,
        {
            "source": "hyperliquid_portfolio",
            "fetched_ms": T,
            "windows": {"allTime": {"pnl": "-10000000", "observed_ms": T - 1000}},
        },
        [],
    )
    # Address C: manual locked with -25M must never be overwritten.
    store.save_global(
        "account_performance:" + C,
        {
            "source": "hyperliquid_portfolio",
            "fetched_ms": T,
            "windows": {"allTime": {"pnl": "-25000000", "observed_ms": T - 1000}},
        },
        [],
    )

    ai_calls = []

    class Client:
        def generate_text(self, *, model, prompt, text_format, reasoning_effort):
            ai_calls.append(prompt)
            assert "顶级笨蛋钱" in prompt
            return json.dumps(
                {
                    "name": "暂无特征",
                    "kind": "stable",
                    "coin": None,
                    "side": None,
                    "reason": "未超过1000万美元门槛，交由模型判断",
                    "selected_dimension": "address_prefix",
                    "evidence_refs": ["address_prefix"],
                },
                ensure_ascii=False,
            )

    report = NamingWorker(store, names, ai_client=Client(), batch_size=4).run_once(now_ms=T)
    assert report["saved"] == 2
    assert len(ai_calls) == 1

    row_a = names.get(A)
    assert row_a["current_name"] == "顶级笨蛋钱0x12"
    assert row_a["kind"] == "stable"
    assert row_a["evidence"]["selected_dimension"] == "account_performance"
    assert row_a["model"] == "rule:account_loss_10m"
    assert names.get(B)["current_name"] is None
    assert names.get(B)["display_name"] == "0xab地址"
    assert names.get(C)["current_name"] == "自定义锁定名称"

    event = store.with_address_notes(
        {
            "addresses": [A],
            "coin": "xyz:CRCL",
            "kinds": ["near_liquidation"],
            "observed_ms": T + 1000,
            "evidence": {
                "position": {"size": "114256.702", "notional": "5403313.69", "unrealized_pnl": "-2922599.77"},
                "liquidation_distance": "0.185",
                "history": {},
            },
        }
    )
    final = format_news(
        DraftBrief(
            title="CRCL多单距清算价约19%，某地址持仓价值约540万美元",
            content="某地址持有的 CRCL 多单当前距清算价约19%，清算价约38.54美元，价格下跌将接近清算。其持仓价值约540万美元，浮亏约292万美元。",
        ),
        event,
    )
    assert final.title == "距清算价约19%，顶级笨蛋钱0x12持仓价值约540万美元CRCL多单，浮亏约292万美元"
    assert "据Odaily监测，顶级笨蛋钱0x12持有的 CRCL 多单" in final.content
    assert "某地址" not in final.title and "某地址" not in final.content


def test_discover_and_manual_add_immediately_insert_into_naming_table(tmp_path):
    store = NewsStore(tmp_path / "sync.sqlite")
    store.initialize()
    assert store.discover(A, source={"kind": "leaderboard"}, now_ms=T, limit=None)
    assert store.add_manual_address(B, now_ms=T, updated_by="op@example.com")["created"] is True
    names = NamingStore(store.path)
    assert names.get(A) is not None and names.get(A)["checked_ms"] == 0
    assert names.get(B) is not None and names.get(B)["checked_ms"] == 0


def test_generic_or_pending_names_never_leak_into_news_copy(tmp_path):
    store, names = setup(tmp_path)
    names.initialize()
    with connect_sqlite(store.path) as conn:
        # Simulate a legacy row still holding 普通地址0x12, while B is pending (current_name=NULL).
        conn.execute(
            "UPDATE hl_news_address_names SET current_name='普通地址0x12',status='active',checked_ms=? WHERE address=?",
            (T, A),
        )
    for addr in (A, B):
        event = store.with_address_notes(
            {
                "addresses": [addr],
                "coin": "BTC",
                "kinds": ["highlighted_address_action"],
                "observed_ms": T + 1000,
                "evidence": {
                    "highlights": ["official_account_high_profit"],
                    "previous_position": {"size": "0", "mark": "60000", "notional": "0"},
                    "position": {"size": "100", "mark": "60000", "notional": "6000000"},
                    "actions": {"open_long_notional": "6000000"},
                    "history": {},
                },
            }
        )
        assert addr not in event["evidence"]["address_names"]
        final = format_news(
            DraftBrief(title="某地址开仓600万美元BTC多单", content="某地址开仓600万美元BTC多单。"),
            event,
        )
        assert "普通地址" not in final.title and "普通地址" not in final.content
        assert final.title.startswith("某地址")
        assert "据Odaily监测，某地址" in final.content

    # Even if a caller injects 普通地址0x12 directly into address_names, format_news rejects it.
    poisoned = {
        "addresses": [A],
        "coin": "BTC",
        "kinds": ["large_position_action"],
        "observed_ms": T + 1000,
        "evidence": {
            "previous_position": {"size": "0", "mark": "60000", "notional": "0"},
            "position": {"size": "100", "mark": "60000", "notional": "6000000"},
            "actions": {"open_long_notional": "6000000"},
            "address_names": {A: "普通地址0x12"},
        },
    }
    cleaned = format_news(DraftBrief(title="某地址开仓BTC多单", content="某地址开仓600万美元BTC多单。"), poisoned)
    assert "普通地址" not in cleaned.title and "普通地址" not in cleaned.content
    assert cleaned.title.startswith("某地址")

    # NamingStore.initialize also scrubs legacy auto 普通地址% rows and claim_due skips non_perp addresses.
    store.schedule_account(B, now_ms=T)
    store.update_account_schedule(B, now_ms=T, tier="non_perp", interval_ms=7 * 86_400_000, qualified=False)
    names.initialize()
    assert names.get(A)["current_name"] is None
    claimed = [row["address"] for row in names.claim_due(now_ms=T, limit=10)]
    assert B not in claimed
