# BigQuant 策略：Asym-DTS H-D3D4 版 中证 500 ETF 趋势跟踪
# ======================================================================
# 策略说明：
#   - H-D3D4 = H 主体（周一用上周五及以前数据重算 WTS）
#              + 周四/周五 EOD 用当周 partial 数据计算 provisional WTS，
#                若与 stored 不同则覆盖，次日按新目标开盘执行
#
#   - 动机：预测一周方向比预测一天更容易；到周四/周五，本周方向多已明朗。
#           把这个信息用最严格的无前视方式（只用截至今天收盘的数据）接入 H。
#
#   - 与 H 原版的唯一差异：handle_data 里多一个 D3D4 provisional 覆盖段
#   - 状态机、DTS、所有参数全部沿用 H 原版
#
# 本地回测表现（2023-04-17 ~ 2026-04-15）：
#   H-base:  +64.80%
#   H-D3D4:  +88.18%（+23.38pp）
#
# ⚠ 稳健性提示：剔除 Top-1（2024-09-27 V 反转）后差距缩至 +16.90pp；
#    剔除 Top-5 后仅 +0.97pp。Alpha 集中在少数 V 型反转事件。详见 README.md。
# ======================================================================

from bigmodule import M, I


# ==================== 初始化函数 ====================
# @param(id="m5", name="initialize")
def m5_initialize_bigquant_run(context):
    from bigtrader.finance.commission import PerOrder

    context.set_commission(PerOrder(buy_cost=0.0003, sell_cost=0.0013, min_cost=5))

    context.index_instrument = '000905.SH'
    context.etf_instrument = '510500.SH'

    # 周线参数（同 H）
    context.W_FLAT = 0.018
    context.W_SAME = 0.009
    context.W_REV  = 0.012

    # 日线参数（同 H）
    context.D_FLAT = 0.007
    context.D_SAME = 0.003
    context.D_REV  = 0.003

    # 状态变量
    context.last_wts = 0
    context.wts_signal = 1
    context.wts_prev_class = 'FLAT'
    context.wts_curr_class = 'FLAT'
    context.wts_week_computed = None

    context.data.sort_values('date', inplace=True)


# ==================== 盘前处理 ====================
# @param(id="m5", name="before_trading_start")
def m5_before_trading_start_bigquant_run(context, data):
    pass


# ==================== Tick 数据处理 ====================
# @param(id="m5", name="handle_tick")
def m5_handle_tick_bigquant_run(context, tick):
    pass


# ==================== 核心算法 ====================
def calculate_amplitude(open_price, high_price, low_price):
    if open_price == 0:
        return 0
    return (high_price - low_price) / open_price


def get_klass(row, amp_val, flat_thr):
    if amp_val < flat_thr:
        return 'FLAT'
    return 'UP' if row['close'] >= row['open'] else 'DOWN'


def seven_rules(prev_class, curr_class, prev_amp, curr_amp, same_thr, rev_thr):
    if prev_class == 'FLAT' and curr_class == 'FLAT':
        return None
    if (prev_class in ['FLAT', 'UP'] and curr_class == 'UP') or \
       (prev_class == 'UP' and curr_class == 'FLAT'):
        return 1
    if (prev_class in ['FLAT', 'DOWN'] and curr_class == 'DOWN') or \
       (prev_class == 'DOWN' and curr_class == 'FLAT'):
        return 0
    amp_diff = abs(curr_amp - prev_amp)
    if prev_class == 'UP' and curr_class == 'UP':
        return 1 if amp_diff >= same_thr else None
    if prev_class == 'DOWN' and curr_class == 'DOWN':
        return -1 if amp_diff >= same_thr else None
    if prev_class == 'UP' and curr_class == 'DOWN':
        return -1 if amp_diff >= rev_thr else None
    if prev_class == 'DOWN' and curr_class == 'UP':
        return 1 if amp_diff >= rev_thr else None
    return None


def compute_dts_signal(df, flat_thr, same_thr, rev_thr):
    signals = {}
    prev_signal = 1
    for i in range(1, len(df)):
        pr = df.iloc[i - 1]
        cr = df.iloc[i]
        pa = calculate_amplitude(pr['open'], pr['high'], pr['low'])
        ca = calculate_amplitude(cr['open'], cr['high'], cr['low'])
        pc = get_klass(pr, pa, flat_thr)
        cc = get_klass(cr, ca, flat_thr)
        ns = seven_rules(pc, cc, pa, ca, same_thr, rev_thr)
        if ns is not None:
            prev_signal = ns
        signals[df.iloc[i]['date']] = 1 if prev_signal == 1 else 0
    return signals


def compute_wts_with_class(df, flat_thr, same_thr, rev_thr):
    """H 原版：仅对完整 5 日周计算信号"""
    import pandas as pd

    df = df.copy()
    df['date'] = pd.to_datetime(df['date'])
    df['week'] = df['date'].dt.to_period('W-MON')
    df['week_num'] = df['date'].dt.strftime('%Y-%W')

    weekly = df.groupby('week').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last',
        'date': 'first', 'week_num': 'first'
    }).reset_index()

    week_counts = df.groupby('week').size()
    weekly['day_count'] = weekly['week'].map(week_counts)
    weekly = weekly[weekly['day_count'] >= 5].copy().reset_index(drop=True)

    if len(weekly) < 2:
        return {}

    signals = {}
    prev_signal = 1
    for i in range(1, len(weekly)):
        pr = weekly.iloc[i - 1]
        cr = weekly.iloc[i]
        pa = calculate_amplitude(pr['open'], pr['high'], pr['low'])
        ca = calculate_amplitude(cr['open'], cr['high'], cr['low'])
        pc = get_klass(pr, pa, flat_thr)
        cc = get_klass(cr, ca, flat_thr)
        ns = seven_rules(pc, cc, pa, ca, same_thr, rev_thr)
        if ns is not None:
            prev_signal = ns
        signals[cr['week_num']] = (1 if prev_signal == 1 else 0, pc, cc)
    return signals


def compute_provisional_wts(df_through_today, flat_thr, same_thr, rev_thr):
    """
    D3D4 核心：用截至今天的数据计算"当前（可能不完整）周"的 provisional WTS。
    前一个参考周必须是完整 5 日周。返回 (signal, prev_class, curr_class)。
    """
    import pandas as pd

    df = df_through_today.copy()
    df['date'] = pd.to_datetime(df['date'])
    df['week'] = df['date'].dt.to_period('W-MON')
    weekly = df.groupby('week').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'
    }).reset_index()
    wc = df.groupby('week').size()
    weekly['day_count'] = weekly['week'].map(wc)
    weekly = weekly.sort_values('week').reset_index(drop=True)

    if len(weekly) < 2:
        return None

    curr = weekly.iloc[-1]
    prev = None
    for i in range(len(weekly) - 2, -1, -1):
        if weekly.iloc[i]['day_count'] >= 5:
            prev = weekly.iloc[i]
            break
    if prev is None:
        return None

    # 传播 prev_sig（完整周）
    prev_sig = 1
    complete = weekly[weekly['day_count'] >= 5].reset_index(drop=True)
    for i in range(1, len(complete)):
        pr = complete.iloc[i - 1]
        cr = complete.iloc[i]
        pa = calculate_amplitude(pr['open'], pr['high'], pr['low'])
        ca = calculate_amplitude(cr['open'], cr['high'], cr['low'])
        pc = get_klass(pr, pa, flat_thr)
        cc = get_klass(cr, ca, flat_thr)
        ns = seven_rules(pc, cc, pa, ca, same_thr, rev_thr)
        if ns is not None:
            prev_sig = 1 if ns == 1 else 0

    # 当前 partial 周
    pa = calculate_amplitude(prev['open'], prev['high'], prev['low'])
    ca = calculate_amplitude(curr['open'], curr['high'], curr['low'])
    pc = get_klass(prev, pa, flat_thr)
    cc = get_klass(curr, ca, flat_thr)
    ns = seven_rules(pc, cc, pa, ca, same_thr, rev_thr)
    sig = (1 if ns == 1 else 0) if ns is not None else prev_sig
    return (sig, pc, cc)


# ==================== 每日交易逻辑 ====================
# @param(id="m5", name="handle_data")
def m5_handle_data_bigquant_run(context, data):
    import pandas as pd
    from datetime import timedelta

    current_dt = data.current_dt
    today_str = current_dt.strftime('%Y-%m-%d')
    current_week_num = current_dt.strftime('%Y-%W')

    index_data = context.data[context.data['instrument'] == context.index_instrument]
    if len(index_data) == 0:
        return

    index_sorted = index_data.sort_values('date').reset_index(drop=True)

    today_rows = index_sorted[index_sorted['date'] == today_str]
    if len(today_rows) == 0:
        return
    today_idx = int(today_rows.index[0])

    # ---------- DTS 信号（用上一个交易日）----------
    if today_idx > 0:
        hist_data = index_sorted.iloc[:today_idx + 1]
        dts_signals = compute_dts_signal(
            hist_data, context.D_FLAT, context.D_SAME, context.D_REV
        )
        prev_trading_date = index_sorted.iloc[today_idx - 1]['date']
        dts_signal = dts_signals.get(prev_trading_date, 1)
    else:
        dts_signal = 1

    # ---------- 步骤 1：H 原版 WTS 重算（周内一次，截至上周五）----------
    if current_week_num != context.wts_week_computed:
        weekday = current_dt.weekday()
        days_since_friday = (weekday + 2) % 7
        if days_since_friday == 0:
            days_since_friday = 7
        last_friday = current_dt - timedelta(days=days_since_friday)
        last_friday_str = last_friday.strftime('%Y-%m-%d')

        last_week_data = index_sorted[index_sorted['date'] <= last_friday_str].copy()
        if len(last_week_data) > 0:
            new_wts = compute_wts_with_class(
                last_week_data,
                context.W_FLAT, context.W_SAME, context.W_REV
            )
            if new_wts:
                if current_week_num in new_wts:
                    s, pc, cc = new_wts[current_week_num]
                else:
                    s, pc, cc = list(new_wts.values())[-1]
                context.wts_signal = s
                context.wts_prev_class = pc
                context.wts_curr_class = cc
        context.wts_week_computed = current_week_num

    # ---------- 步骤 2：D3D4 Provisional 覆盖（周四/周五 EOD）----------
    if current_dt.weekday() in (3, 4):
        hist_through_today = index_sorted.iloc[:today_idx + 1].copy()
        prov = compute_provisional_wts(
            hist_through_today,
            context.W_FLAT, context.W_SAME, context.W_REV
        )
        if prov is not None and prov[0] != context.wts_signal:
            context.wts_signal = prov[0]
            context.wts_prev_class = prov[1]
            context.wts_curr_class = prov[2]

    wts_signal = context.wts_signal
    prev_class = context.wts_prev_class
    curr_class = context.wts_curr_class

    # ---------- H 版状态机 ----------
    if wts_signal == 0:
        target_position = 0
    elif context.last_wts == 0 and wts_signal == 1:
        target_position = 1
    elif prev_class == 'UP' and curr_class == 'UP':
        target_position = 1
    elif prev_class == 'DOWN' and curr_class == 'DOWN':
        target_position = 0
    else:
        target_position = 1 if dts_signal == 1 else 0

    # last_wts 只在周五更新
    if current_dt.weekday() == 4:
        context.last_wts = wts_signal

    # ---------- 执行交易 ----------
    holding = list(context.get_account_positions().keys())

    if target_position == 1 and context.etf_instrument not in holding:
        context.order_target_percent(context.etf_instrument, 1.0)
    elif target_position == 0 and context.etf_instrument in holding:
        context.order_target_percent(context.etf_instrument, 0)


# ==================== 成交回报处理 ====================
# @param(id="m5", name="handle_trade")
def m5_handle_trade_bigquant_run(context, trade):
    pass


# ==================== 委托回报处理 ====================
# @param(id="m5", name="handle_order")
def m5_handle_order_bigquant_run(context, order):
    pass


# ==================== 盘后处理 ====================
# @param(id="m5", name="after_trading")
def m5_after_trading_bigquant_run(context, data):
    pass


# ==================== 模块定义 ====================
# @module(position="-555,-665", comment="""中证 500 指数日线数据""")
m1 = M.input_features_dai.v30(
    input_1=None,
    mode="""SQL""",
    sql="""
SELECT
    date,
    instrument,
    open,
    high,
    low,
    close,
    volume
FROM cn_stock_index_bar1d
WHERE instrument = '000905.SH'
ORDER BY date, instrument
    """,
    expr="""""",
    expr_filters="""""",
    expr_tables="""cn_stock_index_bar1d""",
    extra_fields="""date, instrument""",
    order_by="""date, instrument""",
    expr_drop_na=True,
    extract_data=False,
    m_name="""m1"""
)

# @module(position="-240,-465", comment="""抽取预测数据""")
m2 = M.extract_data_dai.v20(
    sql=m1.data,
    start_date="""2023-04-17""",
    start_date_bound_to_trading_date=True,
    end_date="""2026-04-15""",
    end_date_bound_to_trading_date=True,
    before_start_days=90,
    keep_before=False,
    debug=False,
    m_name="""m2"""
)

# @module(position="-295,-365", comment="""交易，日线，Asym-DTS H-D3D4""")
m5 = M.bigtrader.v53(
    data=m2.data,
    start_date="""2023-04-17""",
    end_date="""2026-04-15""",
    initialize=m5_initialize_bigquant_run,
    before_trading_start=m5_before_trading_start_bigquant_run,
    handle_tick=m5_handle_tick_bigquant_run,
    handle_data=m5_handle_data_bigquant_run,
    handle_trade=m5_handle_trade_bigquant_run,
    handle_order=m5_handle_order_bigquant_run,
    after_trading=m5_after_trading_bigquant_run,
    capital_base=100000,
    frequency="""daily""",
    product_type="""股票""",
    rebalance_period_type="""交易日""",
    rebalance_period_days="""1""",
    rebalance_period_roll_forward=True,
    backtest_engine_mode="""标准模式""",
    before_start_days=0,
    volume_limit=1,
    order_price_field_buy="""open""",
    order_price_field_sell="""open""",
    benchmark="""000905.SH""",
    plot_charts="""全部显示""",
    debug=False,
    backtest_only=False,
    m_name="""m5"""
)
