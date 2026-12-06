"""Sparse pairwise purchase associations. Canonical retail data is never changed."""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from html import escape
from itertools import combinations

import plotly.graph_objects as go
from sqlalchemy import select
try:
    from .analytics import FilterError, PALETTE, chart_style
    from .retail_store import eligible_predicate, retail_tables
except ImportError:
    from analytics import FilterError, PALETTE, chart_style
    from retail_store import eligible_predicate, retail_tables

POPULATION_FILTERS = ('year', 'month', 'region', 'department')
DEFAULTS = dict(level='commodity', min_support='0.01', min_confidence='0.30',
                min_lift='1.20', min_count='50', limit='25')
MAX_PAIR_VISITS = 2_000_000


class MiningLimitError(FilterError):
    pass


def basket_query(engine):
    _, _, p, t = retail_tables(engine)
    return (select(t.c.BASKET_NUM, t.c.PRODUCT_NUM, t.c.PURCHASE_, t.c.SPEND, t.c.UNITS,
                   t.c.STORE_R.label('region'), p.c.DEPARTMENT.label('department'),
                   p.c.COMMODITY.label('commodity'))
            .select_from(t.join(p, t.c.PRODUCT_NUM == p.c.PRODUCT_NUM))
            .where(eligible_predicate(t.c.PURCHASE_)))


def one(args, name, default=''):
    values = args.getlist(name) if hasattr(args, 'getlist') else [args.get(name, default)]
    if len(values) > 1:
        raise FilterError(f'Choose one value for {name}.')
    return (values[0] if values else default).strip()


def thresholds(args):
    config = {key: one(args, key, value) for key, value in DEFAULTS.items()}
    if config['level'] not in ('commodity', 'product'):
        raise FilterError('Choose commodity or product analysis.')
    for key, high in (('min_support', 1), ('min_confidence', 1), ('min_lift', 1000)):
        try:
            value = Decimal(config[key])
            if len(config[key]) > 20 or not value.is_finite() or not 0 <= value <= high:
                raise ValueError
        except (InvalidOperation, ValueError):
            raise FilterError(f'{key} must be a finite number between 0 and {high}.') from None
        config[key] = value
    for key, high in (('min_count', 1_000_000), ('limit', 100)):
        value = config[key]
        if not value.isascii() or not value.isdigit() or len(value) > 7 or not 1 <= int(value) <= high:
            raise FilterError(f'{key} must be an integer between 1 and {high}.')
        config[key] = int(value)
    return config


def filter_rows(rows, args):
    def value(row, name):
        return str(row['PURCHASE_'].year if name == 'year' else row['PURCHASE_'].month) if name in ('year','month') else row[name]
    options = {name: sorted({value(row,name) for row in rows}, key=int if name in ('year','month') else str)
               for name in POPULATION_FILTERS}
    selected = {name: one(args,name) for name in POPULATION_FILTERS}
    for name, item in selected.items():
        if item and item not in options[name]:
            raise FilterError(f'The selected {name} is unavailable. Reset filters and try again.')
    return [row for row in rows if all(not item or value(row,name) == item for name,item in selected.items())], options, selected


def prepare_baskets(rows, level):
    """Positive purchases only, with set membership rather than quantity weights."""
    baskets = defaultdict(set)
    positives = 0
    for row in rows:
        if row['SPEND'] > 0 and row['UNITS'] > 0:
            baskets[row['BASKET_NUM']].add(row['commodity'] if level == 'commodity' else row['PRODUCT_NUM'])
            positives += 1
    return dict(baskets), positives


def mine_pairs(baskets, config):
    """Exact directed rules from sparse unordered pair counts, no dense matrix.

    The denominator is ALL represented positive-purchase baskets, including
    singletons. Marginal pruning is lossless: a pair cannot be more frequent than
    either item. Pruning never changes the population or individual item counts.
    """
    n = len(baskets)
    item_counts = Counter(item for items in baskets.values() for item in set(items))
    required = max(config['min_count'], int((config['min_support'] * n).to_integral_value(rounding=ROUND_CEILING)))
    candidates = {item for item,count in item_counts.items() if count >= required}
    visits = sum((k := len(set(items) & candidates)) * (k - 1) // 2 for items in baskets.values())
    if visits > MAX_PAIR_VISITS:
        raise MiningLimitError('This selection needs too many pair comparisons. Increase support/co-purchase thresholds or narrow year, month, region or department. No partial results were returned.')
    pairs = Counter()
    for items in baskets.values():
        pairs.update(combinations(sorted(set(items) & candidates), 2))
    rules = []
    for (a,b), count in pairs.items():
        if count < required:
            continue
        lift = Decimal(count) * n / (item_counts[a] * item_counts[b])
        if lift < config['min_lift']:
            continue
        for antecedent, consequent in ((a,b),(b,a)):
            confidence = Decimal(count) / item_counts[antecedent]
            if confidence >= config['min_confidence']:
                rules.append(dict(antecedent=antecedent, consequent=consequent,
                                  antecedent_count=item_counts[antecedent], consequent_count=item_counts[consequent],
                                  co_count=count, antecedent_support=Decimal(item_counts[antecedent])/n,
                                  consequent_support=Decimal(item_counts[consequent])/n,
                                  support=Decimal(count)/n, confidence=confidence, lift=lift))
    rules.sort(key=lambda r:(-r['lift'], -r['confidence'], -r['co_count'], r['antecedent'], r['consequent']))
    return dict(rules=rules, item_counts=item_counts, pairs=pairs, required_count=required, pair_visits=visits)


def recommendations(rules, n):
    """A separate evidence floor prevents rare-rule merchandising claims."""
    result = []
    seen = set()
    antecedents = set()
    for rule in rules:
        key = tuple(sorted((rule['antecedent'],rule['consequent'])))
        if key in seen or rule['antecedent'] in antecedents or rule['co_count'] < 30 or rule['support'] < Decimal('0.005') or rule['confidence'] < Decimal('0.20') or rule['lift'] <= 1:
            continue
        seen.add(key)
        antecedents.add(rule['antecedent'])
        result.append(dict(title=f"{rule['antecedent']} → {rule['consequent']}",
                           evidence=f"Co-purchased in {rule['co_count']:,} of {n:,} eligible baskets ({rule['support']:.2%} joint support). Among {rule['antecedent_count']:,} baskets containing the antecedent, {rule['confidence']:.2%} also contained the consequent; lift {rule['lift']:.2f}.",
                           action=f"Test an opt-in {rule['consequent']} suggestion when {rule['antecedent']} is selected. Trial co-merchandising or a bundle offer, coordinate availability, and compare against a comparable-window control before wider rollout. Confirm the items are complementary rather than substitutes."))
        if len(result) == 4:
            break
    return result


def rule_charts(rules, mined):
    if not rules:
        return []
    result = []
    def add(key,title,note,fig):
        result.append(dict(id=key,title=title,note=note,figure=json.loads(chart_style(fig).to_json())))
    pair_rules = {}
    for rule in rules:
        key=tuple(sorted((rule['antecedent'],rule['consequent'])))
        pair_rules[key]=rule['co_count']
    top=sorted(pair_rules.items(),key=lambda item:(-item[1],item[0]))[:12]
    labels=[escape(' + '.join(pair)) for pair,count in top]
    bar=go.Figure(go.Bar(x=[count for pair,count in top],y=labels,orientation='h',marker_color=PALETTE[0],
                        hovertemplate='%{y}<br>Co-purchase baskets: %{x:,}<extra></extra>'))
    bar.update_yaxes(autorange='reversed');bar.update_xaxes(title_text='Co-purchase baskets')
    add('pairs','Frequently co-purchased pairs','Top unordered pairs among displayed qualifying rules; directions are counted once.',bar)
    scatter=go.Figure(go.Scatter(x=[float(r['support']) for r in rules],y=[float(r['confidence']) for r in rules],mode='markers',
                    text=[escape(r['antecedent']+' → '+r['consequent']) for r in rules],
                    customdata=[[float(r['lift']),r['co_count']] for r in rules],
                    marker=dict(size=11,color=[float(r['lift']) for r in rules],colorscale='Viridis',showscale=True,colorbar=dict(title='Lift'),line=dict(width=1,color='white')),
                    hovertemplate='%{text}<br>Joint support: %{x:.2%}<br>Confidence: %{y:.2%}<br>Lift: %{customdata[0]:.2f}<br>Co-purchases: %{customdata[1]:,}<extra></extra>'))
    scatter.update_xaxes(title_text='Joint support',tickformat='.0%');scatter.update_yaxes(title_text='Confidence',tickformat='.0%')
    add('rule-scatter','Support vs confidence','Each point is a displayed directional rule; color shows lift. Reverse rules may overlap.',scatter)
    nodes=sorted({r[k] for r in rules for k in ('antecedent','consequent')},key=lambda item:(-mined['item_counts'][item],item))[:10]
    matrix=[[mined['item_counts'][a] if a==b else mined['pairs'].get(tuple(sorted((a,b))),0) for b in nodes] for a in nodes]
    heatmap=go.Figure(go.Heatmap(x=[escape(n) for n in nodes],y=[escape(n) for n in nodes],z=matrix,colorscale='Blues',
                               colorbar=dict(title='Baskets'),hovertemplate='%{y} + %{x}<br>Basket count: %{z:,}<extra></extra>'))
    add('relationships','Co-purchase relationships','Top 10 items by basket frequency among displayed rules. Diagonal = individual item presence; off-diagonal = co-purchases.',heatmap)
    return result


def build_basket_analysis(engine,args):
    config=thresholds(args)
    with engine.connect() as connection:
        raw=[dict(row) for row in connection.execute(basket_query(engine)).mappings()]
    rows, options, selected=filter_rows(raw,args)
    baskets, positive_records=prepare_baskets(rows,config['level'])
    # Both levels are cheap set constructions, useful for explaining singleton differences.
    commodities,_=prepare_baskets(rows,'commodity')
    products,_=prepare_baskets(rows,'product')
    mined=mine_pairs(baskets,config)
    displayed=mined['rules'][:config['limit']]
    return dict(config=config,options=options,selected=selected,
                kpis=dict(baskets=len(baskets),multi_item=sum(len(items)>1 for items in baskets.values()),
                          items=len(mined['item_counts']),rules=len(mined['rules'])),
                commodity_multi_item=sum(len(items)>1 for items in commodities.values()),
                product_multi_item=sum(len(items)>1 for items in products.values()),
                selected_records=len(rows),positive_records=positive_records,
                excluded_records=len(rows)-positive_records,
                excluded_baskets=len({r['BASKET_NUM'] for r in rows})-len(baskets),
                rules=displayed, required_count=mined['required_count'], pair_visits=mined['pair_visits'],
                charts=rule_charts(displayed,mined),recommendations=recommendations(mined['rules'],len(baskets)),
                generated_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
