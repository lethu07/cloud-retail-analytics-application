"""Explainable sampled-window disengagement risk, never confirmed churn labels."""
import calendar
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from html import escape

import plotly.graph_objects as go
from sqlalchemy import and_, select
try:
    from .analytics import FilterError, PALETTE, chart_style
    from .retail_data import identifier
    from .retail_store import eligible_predicate, retail_tables
except ImportError:
    from analytics import FilterError, PALETTE, chart_style
    from retail_data import identifier
    from retail_store import eligible_predicate, retail_tables

D = Decimal
CATEGORIES = ('Low', 'Medium', 'High', 'Insufficient History', 'Not Scored')
RISK_COLORS = dict(zip(CATEGORIES, ('#07877f','#c27522','#bd4260','#8254b8','#8793a6')))
WEIGHTS = dict(frequency=D('.35'), spending=D('.30'), windows=D('.20'), inactivity=D('.15'))
PROFILE = ('L','AGE_RANGE','MARITAL','INCOME_RANGE','HOMEOWNER','HSHD_COMPOSITION','HH_SIZE','CHILDREN')


def churn_query(engine):
    _, h, _, t = retail_tables(engine)
    return (select(h.c.HSHD_NUM, *(h.c[field] for field in PROFILE), t.c.BASKET_NUM,
                   t.c.PURCHASE_, t.c.SPEND, t.c.UNITS)
            .select_from(h.outerjoin(t,and_(h.c.HSHD_NUM == t.c.HSHD_NUM,eligible_predicate(t.c.PURCHASE_)))))


def load_source(engine):
    households, records = {}, []
    with engine.connect() as connection:
        for row in connection.execute(churn_query(engine)).mappings():
            household = row['HSHD_NUM']
            if household not in households:
                households[household] = {field:row[field] for field in PROFILE}
            if row['PURCHASE_'] is not None:
                records.append({field:row[field] for field in ('HSHD_NUM','BASKET_NUM','PURCHASE_','SPEND','UNITS')})
    return households, records


def one(args,name,default=''):
    values=args.getlist(name) if hasattr(args,'getlist') else [args.get(name,default)]
    if len(values)>1:
        raise FilterError(f'Choose one value for {name}.')
    return (values[0] if values else default).strip()


def controls(args, years, households):
    baseline=one(args,'baseline_year',str(years[-2]) if len(years)>1 else (str(years[0]) if years else ''))
    current=one(args,'comparison_year',str(years[-1]) if len(years)>1 else '')
    for name,value in (('baseline year',baseline),('comparison year',current)):
        if value and value not in {str(y) for y in years}:
            raise FilterError(f'The selected {name} is unavailable in the eligible dataset.')
    if baseline and current and int(baseline)>=int(current):
        raise FilterError('The baseline year must precede the comparison year.')
    medium,high=one(args,'medium_threshold','30'),one(args,'high_threshold','60')
    if any(not v.isascii() or not v.isdigit() or len(v)>3 for v in (medium,high)) or not 0<=int(medium)<int(high)<=100:
        raise FilterError('Risk thresholds must be integers with 0 ≤ medium < high ≤ 100.')
    loyalty=one(args,'loyalty');risk=one(args,'risk');household=one(args,'household')
    if loyalty and loyalty not in {p['L'] or 'Unknown' for p in households.values()}:
        raise FilterError('The selected loyalty membership is unavailable.')
    if risk and risk not in CATEGORIES:
        raise FilterError('Choose a valid risk category.')
    if household:
        try:household=identifier(household,'HSHD_NUM')
        except ValueError:raise FilterError('Household ID must be a nonnegative integer identifier.') from None
    return dict(baseline_year=int(baseline) if baseline else None,comparison_year=int(current) if current else None,
                medium_threshold=int(medium),high_threshold=int(high),loyalty=loyalty,risk=risk,household=household)


def comparable_windows(records,previous,current):
    coverage=defaultdict(set)
    for row in records:
        day=row['PURCHASE_']
        if day.year in (previous,current):coverage[day.year,day.month].add(day.day)
    return [dict(month=m,label=calendar.month_abbr[m],days=sorted(coverage[previous,m]&coverage[current,m]),
                 previous_days=len(coverage[previous,m]),current_days=len(coverage[current,m]))
            for m in range(8,13) if previous is not None and current is not None and coverage[previous,m]&coverage[current,m]]


def percentage_change(previous,current):
    return (D(current)-D(previous))/D(previous)*100 if previous>0 else None


def decline(previous,current):
    change=percentage_change(previous,current)
    return min(D(100),max(D(0),-change)) if change is not None else None


def category(score,medium=30,high=60):
    return 'Low' if score<medium else 'Medium' if score<high else 'High'


def risk_score(previous,current,window_count,trailing,medium=30,high=60):
    components=dict(frequency=decline(previous['baskets'],current['baskets']),
                    spending=decline(previous['spending'],current['spending']),
                    windows=decline(previous['active'],current['active']),
                    inactivity=min(D(100),max(D(0),D(trailing)*100/window_count)) if window_count else None)
    if window_count<2:
        reason='At least two comparable monthly observation windows are required.'
        label='Not Scored'
    elif previous['baskets']==0:
        reason='No positive-purchase baseline in the comparable windows.'
        label='Not Scored'
    elif previous['baskets']<2 or previous['active']<2:
        reason='Baseline requires at least two positive-purchase baskets across two observed windows.'
        label='Insufficient History'
    elif previous['spending']<=0:
        reason='Previous net spending is zero or negative; spending-decline percentage is undefined.'
        label='Insufficient History'
    elif any(value is None for value in components.values()):
        reason='A required component is undefined; weights are not redistributed.'
        label='Insufficient History'
    else:
        score=sum((WEIGHTS[key]*value for key,value in components.items()),D(0)).quantize(D('.01'),rounding=ROUND_HALF_UP)
        return dict(score=score,category=category(score,medium,high),components=components,reason='Explainable heuristic; not a probability or confirmed churn.')
    return dict(score=None,category=label,components=components,reason=reason)


def diagnostic(records,households,previous,current,positive=False,matched=None):
    sets={previous:set(),current:set()}
    any_eligible={row['HSHD_NUM'] for row in records}
    for row in records:
        day=row['PURCHASE_']
        if day.year not in sets or (matched is not None and day.day not in matched.get(day.month,())):continue
        if positive and not (row['SPEND']>0 and row['UNITS']>0):continue
        sets[day.year].add(row['HSHD_NUM'])
    a,b=sets[previous],sets[current]
    return dict(baseline=len(a),current=len(b),repeat=len(a&b),previous_only=len(a-b),current_only=len(b-a),
                neither_period=len(set(households)-a-b),never_eligible=len(set(households)-any_eligible),
                repeat_rate=D(len(a&b))*100/len(a) if a else None)


def retention(row):
    p,c=row['previous'],row['current']
    evidence=f"{p['baskets']} → {c['baskets']} positive-purchase baskets; net spending {p['spending']:,.2f} → {c['spending']:,.2f}; active windows {p['active']} → {c['active']}."
    if row['segment']=='Current period only':
        action='Offer onboarding and a relevant next-visit incentive. Newly observed here does not necessarily mean a new customer.'
    elif row['segment']=='Never observed':
        action='Verify coverage and contact permissions before outreach. No eligible records are not evidence of churn.'
    elif row['score'] is None:
        action='Collect more comparable history before risk-targeted offers. '+row['reason']
    elif row['category']=='High':
        action='Test a personalized re-engagement offer and monitor the next comparable shopping window; disengagement is not confirmed.'
    elif row['components']['frequency']>=30:
        action='Test relevant shopping incentives to address the observed decline in purchase frequency.'
    elif row['components']['spending']>=30:
        action='Investigate value-oriented promotions and returns/adjustments before interpreting the spending decline.'
    elif row['category']=='Medium':
        action='Test a targeted engagement message and monitor the next comparable observation window.'
    else:
        action='Consider loyalty rewards and continue monitoring; low heuristic risk does not guarantee future retention.'
    return dict(evidence=evidence,action=action)


def household_features(households,records,config,windows):
    previous,current=config['baseline_year'],config['comparison_year']
    matched={w['month']:set(w['days']) for w in windows}
    stats={}
    def new():return dict(spending=D('0.00'),basket_ids=set(),active_ids=set(),dates=[])
    any_eligible={row['HSHD_NUM'] for row in records}
    for row in records:
        day=row['PURCHASE_']
        if day.year not in (previous,current) or day.day not in matched.get(day.month,()):continue
        state=stats.setdefault((row['HSHD_NUM'],day.year),new())
        state['spending']+=row['SPEND']
        if row['SPEND']>0 and row['UNITS']>0:
            state['basket_ids'].add(row['BASKET_NUM']);state['active_ids'].add(day.month);state['dates'].append(day)
    result=[]
    for household,profile in sorted(households.items(),key=lambda item:int(item[0])):
        states=[stats.get((household,year),new()) for year in (previous,current)]
        p,c=[dict(spending=s['spending'],baskets=len(s['basket_ids']),active=len(s['active_ids'])) for s in states]
        trailing=0
        for window in reversed(windows):
            if window['month'] in states[1]['active_ids']:break
            trailing+=1
        segment=('Repeat observed' if p['baskets'] and c['baskets'] else 'Previous period only' if p['baskets']
                 else 'Current period only' if c['baskets'] else 'Never observed' if household not in any_eligible else 'No comparable positive purchases')
        last=max(states[0]['dates']+states[1]['dates'],default=None)
        row=dict(household=household,profile=profile,previous=p,current=c,segment=segment,
                 spending_change=percentage_change(p['spending'],c['spending']),frequency_change=percentage_change(p['baskets'],c['baskets']),
                 active_change=c['active']-p['active'],trailing=trailing,last_purchase=last,
                 last_window=f'{last.year}-{last.month:02}' if last else None,
                 previous_activity=[int(w['month'] in states[0]['active_ids']) for w in windows],
                 current_activity=[int(w['month'] in states[1]['active_ids']) for w in windows],
                 **risk_score(p,c,len(windows),trailing,config['medium_threshold'],config['high_threshold']))
        row['recommendation']=retention(row)
        result.append(row)
    return result


def cohort_kpis(rows):
    baseline=sum(r['previous']['baskets']>0 for r in rows)
    repeat=sum(r['previous']['baskets']>0 and r['current']['baskets']>0 for r in rows)
    counts=Counter(r['category'] for r in rows)
    return dict(households=len(rows),baseline=baseline,repeat=repeat,high=counts['High'],medium=counts['Medium'],low=counts['Low'],
                insufficient=counts['Insufficient History'],not_scored=counts['Not Scored'],
                repeat_rate=D(repeat)*100/baseline if baseline else None,
                high_historical_spending=sum((r['previous']['spending'] for r in rows if r['category']=='High'),D('0.00')))


def sensitivity(rows,medium,high):
    result=[]
    for name,delta in (('Lower cutoffs',-10),('Selected cutoffs',0),('Higher cutoffs',10)):
        m=min(99,max(0,medium+delta));h=min(100,max(m+1,high+delta))
        counts=Counter(category(r['score'],m,h) for r in rows if r['score'] is not None)
        result.append(dict(label=name,medium=m,high=h,low=counts['Low'],medium_count=counts['Medium'],high_count=counts['High'],
                           unscored=sum(r['score'] is None for r in rows)))
    return result


def churn_charts(rows,windows,medium=30,high=60):
    if not rows:return []
    result=[]
    def add(key,title,note,figure):
        result.append(dict(id=key,title=title,note=note,figure=json.loads(chart_style(figure).to_json())))
    counts=Counter(r['category'] for r in rows)
    add('risk-categories','Household risk distribution','Includes insufficient-history and unscored households.',
        go.Figure(go.Bar(x=list(CATEGORIES),y=[counts[c] for c in CATEGORIES],marker_color=[RISK_COLORS[cat] for cat in CATEGORIES])))
    for key,title,field,axis in (('spending','Previous vs current spending','spending','Net spending'),('frequency','Previous vs current purchase frequency','baskets','Distinct positive-purchase baskets')):
        fig=go.Figure()
        for i,cat in enumerate(CATEGORIES):
            group=[r for r in rows if r['category']==cat]
            if group:fig.add_scatter(name=cat,x=[float(r['previous'][field]) for r in group],y=[float(r['current'][field]) for r in group],
                text=[r['household'] for r in group],mode='markers',marker=dict(color=RISK_COLORS[cat],size=8,opacity=.75),
                hovertemplate='Household %{text}<br>Previous: %{x:,.2f}<br>Current: %{y:,.2f}<extra>%{fullData.name}</extra>')
        values=[float(r[period][field]) for r in rows for period in ('previous','current')];vmin,vmax=min(values,default=0),max(values,default=1)
        fig.add_shape(type='line',x0=vmin,y0=vmin,x1=vmax,y1=vmax,line=dict(color='#97a4ba',dash='dot'))
        fig.update_xaxes(title_text='Previous · '+axis);fig.update_yaxes(title_text='Current · '+axis)
        add(key,title,'The dotted line marks equal values. Overlapping points remain distinct households in the table.',fig)
    scored=[float(r['score']) for r in rows if r['score'] is not None]
    bins=Counter(min(19,int(value//5)) for value in scored)
    hist=go.Figure(go.Bar(x=[i*5+2.5 for i in range(20)],y=[bins[i] for i in range(20)],width=4.6,marker_color=PALETTE[0],
                          customdata=[f'{i*5}–'+('<'+str((i+1)*5) if i<19 else '100') for i in range(20)],
                          hovertemplate='Score bin %{customdata}<br>Households: %{y}<extra></extra>'))
    for cutoff,color in ((medium,PALETTE[2]),(high,PALETTE[4])):
        hist.add_shape(type='line',x0=cutoff,x1=cutoff,y0=0,y1=1,yref='paper',line=dict(color=color,dash='dot'))
    if not scored:hist.add_annotation(text='No scored households in this selection',xref='paper',yref='paper',x=.5,y=.5,showarrow=False)
    hist.update_xaxes(title_text='Heuristic risk score',range=[0,100]);hist.update_yaxes(title_text='Households')
    add('scores','Risk-score distribution','Only households with sufficient comparable baseline history are included; scores are not probabilities.',hist)
    activity=go.Figure()
    for period,label,color in (('previous','Previous period',PALETTE[0]),('current','Current period',PALETTE[1])):
        activity.add_bar(name=label,x=[w['label'] for w in windows],y=[sum(r[period+'_activity'][i] for r in rows) for i in range(len(windows))],marker_color=color,
                         customdata=[len(w['days']) for w in windows],hovertemplate='%{x}<br>Active households: %{y}<br>Matched days per year: %{customdata}<extra>%{fullData.name}</extra>')
    activity.update_layout(barmode='group');activity.update_yaxes(title_text='Active households')
    add('activity','Shopping activity across observed windows','Only common day-of-month coverage is compared. Missing calendar dates never become inactive windows.',activity)
    loyalty=sorted({r['profile']['L'] or 'Unknown' for r in rows});fig=go.Figure()
    for i,cat in enumerate(CATEGORIES):
        fig.add_bar(name=cat,x=[escape(l) for l in loyalty],y=[sum(r['category']==cat and (r['profile']['L'] or 'Unknown')==l for r in rows) for l in loyalty],marker_color=RISK_COLORS[cat])
    fig.update_layout(barmode='stack');fig.update_xaxes(title_text='Loyalty: Y = member, N = nonmember');fig.update_yaxes(title_text='Households')
    add('loyalty','Risk breakdown by loyalty','Raw group counts depend on group size and do not establish a loyalty-program effect.',fig)
    return result


def build_churn_analysis(engine,args):
    households,records=load_source(engine)
    years=sorted({row['PURCHASE_'].year for row in records})
    config=controls(args,years,households)
    windows=comparable_windows(records,config['baseline_year'],config['comparison_year'])
    all_rows=household_features(households,records,config,windows)
    # Sensitivity uses the loyalty/household cohort BEFORE risk-category filtering.
    cohort=[r for r in all_rows if (not config['loyalty'] or (r['profile']['L'] or 'Unknown')==config['loyalty'])
            and (not config['household'] or r['household']==config['household'])]
    rows=[r for r in cohort if not config['risk'] or r['category']==config['risk']]
    valid=len(windows)>=2
    ranked=sorted((r for r in rows if r['score'] is not None),key=lambda r:(-r['score'],-r['previous']['spending'],int(r['household'])))
    matched={w['month']:set(w['days']) for w in windows}
    return dict(config=config,years=years,loyalty_options=sorted({p['L'] or 'Unknown' for p in households.values()}),categories=CATEGORIES,
                windows=windows,valid=valid,rows=rows,kpis=cohort_kpis(rows),
                segments=dict(Counter(r['segment'] for r in rows)),
                canonical=diagnostic(records,households,config['baseline_year'],config['comparison_year']),
                activity=diagnostic(records,households,config['baseline_year'],config['comparison_year'],True,matched),
                sensitivity=sensitivity(cohort,config['medium_threshold'],config['high_threshold']),
                top_high=[r for r in ranked if r['category']=='High'][:10],
                charts=churn_charts(rows,windows,config['medium_threshold'],config['high_threshold']) if valid else [],
                generated_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
