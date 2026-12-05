"""Read-only dashboard analytics over one joined, eligible database snapshot.

All totals use signed line items. Monetary arithmetic remains Decimal until chart
serialization; category baskets and households are distinct within each group.
"""
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from html import escape

import plotly.graph_objects as go
from sqlalchemy import select
try:
    from .retail_store import eligible_predicate, retail_tables
except ImportError:
    from retail_store import eligible_predicate, retail_tables

FILTERS = ('year', 'month', 'region', 'department', 'commodity', 'loyalty')
PALETTE = ['#3158d5', '#07877f', '#c27522', '#8254b8', '#bd4260']
MONTH_LABELS = {8:'Aug 25–31', 9:'Sep 24–30', 10:'Oct 25–31', 11:'Nov 24–30', 12:'Dec 25–31'}
ZERO = Decimal('0.00')


class FilterError(ValueError):
    pass


def dashboard_query(engine):
    _, h, p, t = retail_tables(engine)
    return (select(t.c.BASKET_NUM, t.c.HSHD_NUM, t.c.PRODUCT_NUM, t.c.PURCHASE_,
                   t.c.SPEND, t.c.UNITS, t.c.STORE_R.label('region'),
                   p.c.DEPARTMENT.label('department'), p.c.COMMODITY.label('commodity'),
                   p.c.BRAND_TY.label('brand'), h.c.L.label('loyalty'), h.c.INCOME_RANGE.label('income'))
            .select_from(t.join(h, t.c.HSHD_NUM == h.c.HSHD_NUM).join(p, t.c.PRODUCT_NUM == p.c.PRODUCT_NUM))
            .where(eligible_predicate(t.c.PURCHASE_)))


def load_rows(engine):
    # One SELECT ensures options, filters, KPIs and charts use the same data.
    # No cache: the next request observes any successful dataset replacement.
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(dashboard_query(engine)).mappings()]


def filter_value(row, name):
    if name == 'year':
        return str(row['PURCHASE_'].year)
    if name == 'month':
        return str(row['PURCHASE_'].month)
    return row[name] if row[name] is not None else 'Unknown'


def resolve_filters(rows, args):
    options = {name: sorted({filter_value(r, name) for r in rows}, key=int if name in ('year','month') else str)
               for name in FILTERS}
    selected = {}
    for name in FILTERS:
        values = args.getlist(name) if hasattr(args, 'getlist') else [args.get(name, '')]
        if len(values) > 1:
            raise FilterError(f'Choose one value for {name}.')
        value = (values[0] if values else '').strip()
        if value and value not in options[name]:
            raise FilterError(f'The selected {name} is unavailable in the current dataset. Reset filters and try again.')
        selected[name] = value
    matching = [r for r in rows if all(not value or filter_value(r, name) == value for name,value in selected.items())]
    return matching, options, selected


def average(total, count):
    return (total / count).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if count else None


def metrics(rows):
    spending = sum((r['SPEND'] for r in rows), ZERO)
    baskets = len({r['BASKET_NUM'] for r in rows})
    households = len({r['HSHD_NUM'] for r in rows})
    return dict(records=len(rows), spending=spending, baskets=baskets, households=households,
                basket_value=average(spending,baskets), units=sum(r['UNITS'] for r in rows),
                products=len({r['PRODUCT_NUM'] for r in rows}), frequency=average(Decimal(baskets),households),
                spending_per_household=average(spending,households),
                observed_dates=len({r['PURCHASE_'] for r in rows}))


def grouped(rows, field):
    groups = defaultdict(list)
    for row in rows:
        label = (row['PURCHASE_'].year,row['PURCHASE_'].month) if field == 'monthly' else row[field]
        groups[label if label is not None else 'Unknown'].append(row)
    return [dict(label=label, **metrics(items)) for label,items in sorted(groups.items(),key=lambda item:item[0] if field == 'monthly' else str(item[0]))]


def summarize(rows):
    return dict(kpis=metrics(rows), groups={name:grouped(rows,name) for name in
                ('monthly','department','commodity','loyalty','brand','region','income')},
                negative_spend_records=sum(r['SPEND'] < 0 for r in rows),
                unknown_income_households=len({r['HSHD_NUM'] for r in rows if r['income'] is None}),
                first_date=min((r['PURCHASE_'] for r in rows), default=None),
                last_date=max((r['PURCHASE_'] for r in rows), default=None))


def insights(summary):
    """Descriptive findings with measured recommendations, never causal claims."""
    k = summary['kpis']; groups = summary['groups']
    if not k['records']:
        return [dict(title='No matching observations', finding='This filter combination has no eligible transaction records.',
                     recommendation='Broaden or reset filters to inspect another sampled observation window.')]
    result=[]
    def add(title,finding,recommendation):
        result.append(dict(title=title,finding=finding,recommendation=recommendation))
    for field,title,action in (
        ('department','Department focus','Review availability and category allocation for this department within comparable observation windows.'),
        ('commodity','Commodity focus','Review stock availability and assortment for this commodity before the next comparable window.'),
        ('region','Regional focus','Compare local assortment and basket value before changing regional allocation.')):
        lead=max(groups[field],key=lambda x:(x['spending'],str(x['label'])))
        share=f" ({lead['spending']/k['spending']*100:.1f}% of net spending)" if k['spending']>0 and lead['spending']>=0 else ''
        add(title,f"{lead['label']} has the highest net spending: {lead['spending']:,.2f}{share} across {lead['baskets']:,} matching baskets.",action)
    loyalty={g['label']:g for g in groups['loyalty']}
    if 'Y' in loyalty and 'N' in loyalty:
        y,n=loyalty['Y'],loyalty['N']
        add('Loyalty purchase frequency',f"Active members show {y['frequency']:,.2f} baskets per household; active nonmembers show {n['frequency']:,.2f}. Sample sizes: {y['households']:,} and {n['households']:,} households.",
            'Test a targeted loyalty offer and compare comparable windows. Membership differences are descriptive and do not establish program impact.')
    brands={g['label']:g for g in groups['brand']}
    if 'NATIONAL' in brands and 'PRIVATE' in brands:
        add('Brand mix',f"National-label net spending is {brands['NATIONAL']['spending']:,.2f}; private-label net spending is {brands['PRIVATE']['spending']:,.2f}.",
            'Review private-label assortment by commodity before trialing placement changes. Brand type does not identify individual brands or margins.')
    monthly=groups['monthly']
    if monthly:
        lead=max(monthly,key=lambda x:x['spending']);year,month=lead['label']
        add('Strongest observed window',f"{MONTH_LABELS[month]}, {year} leads with {lead['spending']:,.2f} across {lead['observed_dates']} observed dates.",
            'Compare the same sampled dates across years before drawing seasonal conclusions. Missing dates are not assumed to have zero demand.')
    if summary['unknown_income_households']:
        add('Demographic coverage',f"Income is unknown for {summary['unknown_income_households']:,} active households in this selection.",
            'Keep the Unknown category visible; avoid inferring income from missing values or excluding these households from overall totals.')
    if summary['negative_spend_records']:
        add('Signed spending',f"{summary['negative_spend_records']:,} matching line items have negative spending and remain included in net totals.",
            'Review returns and adjustments separately before interpreting changes in purchase demand.')
    return result


def chart_style(fig, horizontal=False):
    fig.update_layout(template='plotly_white',font=dict(family='Arial, sans-serif',size=12,color='#17233c'),
                      paper_bgcolor='rgba(0,0,0,0)',plot_bgcolor='rgba(0,0,0,0)',
                      margin=dict(l=20,r=20,t=15,b=40),height=330,autosize=True,
                      colorway=PALETTE,legend=dict(orientation='h',y=1.12),
                      hoverlabel=dict(bgcolor='#17233c',font_color='white'))
    fig.update_xaxes(automargin=True,zeroline=True,zerolinecolor='#b9c4d6')
    fig.update_yaxes(automargin=True,zeroline=True,zerolinecolor='#b9c4d6')
    return fig


def category_chart(items, value='spending', horizontal=False, label=None):
    items=sorted(items,key=lambda g:(g[value],str(g['label'])),reverse=True)
    names=[escape(str(g['label'])) for g in items]
    values=[float(g[value]) for g in items]
    custom=[[g['baskets'],g['households'],g['units'],str(g['basket_value']),str(g['frequency'])] for g in items]
    hover = ('%{y}<br>' + (label or 'Net spending') + ': %{x:,.2f}' if horizontal
             else '%{x}<br>' + (label or 'Net spending') + ': %{y:,.2f}')
    hover += '<br>Matching baskets: %{customdata[0]:,}<br>Active households: %{customdata[1]:,}<br>Net units: %{customdata[2]:,}<br>Net basket value: %{customdata[3]}<br>Baskets / active household: %{customdata[4]}<extra></extra>'
    fig=go.Figure(go.Bar(x=values if horizontal else names,y=names if horizontal else values,
                        orientation='h' if horizontal else 'v',customdata=custom,hovertemplate=hover,
                        marker_color=[PALETTE[i%len(PALETTE)] for i in range(len(items))]))
    if horizontal:
        fig.update_yaxes(autorange='reversed');fig.update_xaxes(title_text=label or 'Net spending')
    else:
        fig.update_yaxes(title_text=label or 'Net spending')
    return chart_style(fig,horizontal)


def charts(summary):
    groups=summary['groups']; result=[]
    def add(key,title,note,fig,items):
        # Escape category text for Plotly, and let Jinja tojson escape embedded JSON.
        result.append(dict(id=key,title=title,note=note,figure=json.loads(fig.to_json()),
                           rows=[dict(label=f'{MONTH_LABELS[g["label"][1]]}, {g["label"][0]}' if isinstance(g['label'],tuple) else g['label'],
                                      spending=g['spending'],baskets=g['baskets'],households=g['households'],frequency=g['frequency']) for g in items]))
    monthly=groups['monthly']; fig=go.Figure()
    lookup={g['label']:g for g in monthly}
    for year in sorted({g['label'][0] for g in monthly}):
        months=sorted({g['label'][1] for g in monthly})
        entries=[lookup.get((year,m)) for m in months]
        fig.add_bar(name=str(year),x=[MONTH_LABELS[m] for m in months],
                    y=[float(g['spending']) if g else None for g in entries],
                    customdata=[[g['observed_dates'],g['baskets']] if g else [None,None] for g in entries],
                    hovertemplate='%{x}<br>Net spending: %{y:,.2f}<br>Observed dates: %{customdata[0]}<br>Baskets: %{customdata[1]:,}<extra>%{fullData.name}</extra>')
    fig.update_layout(barmode='group');fig.update_yaxes(title_text='Net spending')
    add('monthly','Monthly spending comparison','Each bar covers only the permitted seven-day window. Unobserved windows are not filled with zero.',chart_style(fig),monthly)
    add('departments','Department performance','Matching line-item spending; hover for basket and unit metrics.',category_chart(groups['department'],horizontal=True),groups['department'])
    top=sorted(groups['commodity'],key=lambda g:(-g['spending'],str(g['label'])))[:10]
    add('commodities','Top 10 commodities','Ranked by signed net spending in the current selection.',category_chart(top,horizontal=True),top)
    add('loyalty-spending','Loyalty spending','Y = member; N = nonmember. Totals depend on group size.',category_chart(groups['loyalty']),groups['loyalty'])
    add('loyalty-frequency','Loyalty purchase frequency','Distinct matching baskets ÷ active households in each membership group; not an annualized rate.',category_chart(groups['loyalty'],value='frequency',label='Baskets / active household'),groups['loyalty'])
    add('brands','National vs private label','Brand type comparison. Shared baskets can appear in both groups.',category_chart(groups['brand']),groups['brand'])
    add('regions','Regional shopping behavior','Hover for average net basket value and purchase frequency. Regions are not individual stores.',category_chart(groups['region']),groups['region'])
    income_order={'UNDER 35K':0,'35-49K':1,'50-74K':2,'75-99K':3,'100-150K':4,'150K+':5,'Unknown':6}
    income=sorted(groups['income'],key=lambda g:(income_order.get(g['label'],6),str(g['label'])))
    income_fig=category_chart(income)
    income_fig.update_xaxes(categoryorder='array',categoryarray=[escape(str(g['label'])) for g in income])
    add('income','Income-category spending','Unknown income is retained. Categories are household attributes, not inferred income.',income_fig,income)
    return result


def build_dashboard(engine,args):
    rows=load_rows(engine)
    matching,options,selected=resolve_filters(rows,args)
    summary=summarize(matching)
    return dict(**summary,options=options,selected=selected,insights=insights(summary),
                charts=charts(summary) if matching else [],
                generated_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'),
                all_records=len(rows))
