"""Chronological historical holdout demand prediction over observed eligible dates."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
import json
import math

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import select
try:
    from .analytics import FilterError, PALETTE, chart_style
    from .holiday_calendar import load_calendar
    from .retail_store import eligible_predicate, retail_tables
except ImportError:
    from analytics import FilterError, PALETTE, chart_style
    from holiday_calendar import load_calendar
    from retail_store import eligible_predicate, retail_tables

MODEL_LABELS={'mean':'Training mean','calendar':'Calendar Ridge','holiday':'Calendar + holiday Ridge'}
NUMERIC=['position']
EXTERNAL=['is_holiday','days_until_next','days_since_previous']
MIN_TRAIN=20
MIN_TEST=7
ALPHA=10.0


def forecast_query(engine):
    _,_,p,t=retail_tables(engine)
    return (select(t.c.PURCHASE_,t.c.SPEND,t.c.UNITS,t.c.STORE_R.label('region'),p.c.DEPARTMENT.label('department'))
            .select_from(t.join(p,t.c.PRODUCT_NUM==p.c.PRODUCT_NUM)).where(eligible_predicate(t.c.PURCHASE_)))


def one(args,name,default=''):
    values=args.getlist(name) if hasattr(args,'getlist') else [args.get(name,default)]
    if len(values)>1:raise FilterError(f'Choose one value for {name}.')
    return (values[0] if values else default).strip()


def aggregate_daily(rows):
    daily={}
    for row in rows:
        day=row['PURCHASE_']
        item=daily.setdefault(day,dict(date=day,units=0,spending=Decimal('0.00'),records=0))
        item['units']+=row['UNITS'];item['spending']+=row['SPEND'];item['records']+=1
    return [daily[day] for day in sorted(daily)]


def join_calendar(daily,calendar):
    if not calendar['available']:return [dict(row) for row in daily]
    names=defaultdict(list)
    for item in calendar['records']:names[item['date']].append(item['name'])
    days=sorted(names)
    result=[]
    for row in daily:
        day=row['date'];previous=bisect_right(days,day)-1;following=bisect_left(days,day)
        if previous<0 or following>=len(days):raise ValueError('External calendar does not bracket all observed dates.')
        since=(day-days[previous]).days;until=(days[following]-day).days
        group='Holiday date' if day in names else 'Within 3 days (nonholiday)' if min(since,until)<=3 else 'Other eligible dates'
        result.append(dict(**row,holiday_name='; '.join(names[day]) if day in names else None,is_holiday=int(day in names),
                           since_previous=since,until_next=until,proximity_group=group))
    return result


def feature_frame(rows,external=False):
    # Explicit allowlist: target, test demand, transaction counts and spending
    # never become predictors. Everything derives from dates or the public calendar.
    features=[]
    for row in rows:
        day=row['date']
        item=dict(month=str(day.month),weekday=str(day.weekday()),position=day.day-(24 if day.month in (9,11) else 25)+1)
        if external:
            item.update(is_holiday=row['is_holiday'],days_until_next=min(30,row['until_next']),days_since_previous=min(30,row['since_previous']))
        features.append(item)
    return pd.DataFrame(features,columns=['month','weekday']+NUMERIC+(EXTERNAL if external else []))


def ridge_pipeline(external=False):
    preprocess=ColumnTransformer([
        ('categories',OneHotEncoder(handle_unknown='ignore',sparse_output=False),['month','weekday']),
        ('numeric',StandardScaler(),NUMERIC+(EXTERNAL if external else []))],remainder='drop',sparse_threshold=0)
    return Pipeline([('preprocess',preprocess),('regression',Ridge(alpha=ALPHA,solver='lsqr',tol=1e-8))])


def error_metrics(actual,predicted):
    actual=np.asarray(actual,dtype=float);predicted=np.asarray(predicted,dtype=float)
    if actual.size==0 or actual.shape!=predicted.shape or not np.isfinite(actual).all() or not np.isfinite(predicted).all():
        raise ValueError('Metrics require finite paired nonempty observations.')
    absolute=np.abs(actual-predicted);denominator=float(np.abs(actual).sum())
    return dict(mae=float(absolute.mean()),rmse=float(np.sqrt(np.mean((actual-predicted)**2))),
                wape=float(absolute.sum()/denominator*100) if denominator else None)


def improvement(reference,value):
    return (reference-value)/reference*100 if reference else None


def chronological_split(rows):
    years=sorted({r['date'].year for r in rows})
    if len(years)<2:return [],[], 'At least two eligible years are needed for chronological evaluation.'
    latest=years[-1];train=[r for r in rows if r['date'].year<latest];test=[r for r in rows if r['date'].year==latest]
    if len(train)<MIN_TRAIN or len(test)<MIN_TEST:
        return train,test,f'Insufficient observations: need at least {MIN_TRAIN} training dates and {MIN_TEST} holdout dates; found {len(train)} and {len(test)}. Missing dates are not filled.'
    return train,test,None


def evaluate_models(rows,target,external_available):
    train,test,reason=chronological_split(rows)
    base=dict(train=train,test=test,reason=reason,models=[],predictions=[],holiday_improvement=None)
    if reason:return base
    ytrain=np.array([float(r[target]) for r in train]);actual=np.array([float(r[target]) for r in test])
    output={}
    for key in ('mean','calendar','holiday'):
        if key=='holiday' and not external_available:continue
        external=key=='holiday';xtrain=feature_frame(train,external);xtest=feature_frame(test,external)
        model=Pipeline([('regression',DummyRegressor(strategy='mean'))]) if key=='mean' else ridge_pipeline(external)
        model.fit(xtrain,ytrain)
        predicted=model.predict(xtest)
        output[key]=predicted
        measures=error_metrics(actual,predicted)
        base['models'].append(dict(key=key,label=MODEL_LABELS[key],**measures,train_count=len(train),test_count=len(test)))
    reference=base['models'][0]['mae']
    for item in base['models']:item['baseline_improvement']=improvement(reference,item['mae'])
    if external_available:base['holiday_improvement']=improvement(base['models'][1]['mae'],base['models'][2]['mae'])
    base['predictions']=[dict(date=row['date'],actual=float(row[target]),holiday_name=row.get('holiday_name'),
                              proximity_group=row.get('proximity_group','Unavailable'),
                              **{key:float(values[i]) for key,values in output.items()},
                              residual=float(actual[i]-output['holiday' if external_available else 'calendar'][i])) for i,row in enumerate(test)]
    return base


def holiday_groups(rows,target):
    groups=defaultdict(list)
    for row in rows:groups[row['proximity_group']].append(row)
    result=[]
    for name in ('Holiday date','Within 3 days (nonholiday)','Other eligible dates'):
        items=groups[name]
        result.append(dict(label=name,count=len(items),total=sum((r[target] for r in items),Decimal(0)),
                           mean=sum(float(r[target]) for r in items)/len(items) if items else None,
                           insufficient=len(items)<5))
    return result


def findings(model,groups,external_available,target):
    result=[]
    def add(title,text,action):result.append(dict(title=title,finding=text,action=action))
    if model['reason']:
        add('More comparable history needed',model['reason'],'Collect additional eligible historical observations before using predictions for inventory or staffing.')
        return result
    best=min(model['models'],key=lambda r:r['mae'])
    add('Chronological model comparison',f"{best['label']} has the lowest observed holdout MAE ({best['mae']:,.2f}) on {len(model['test'])} dates.",
        'Use this small historical comparison to plan further validation, not as an automated inventory order or staffing forecast. Collect more years before operational use.')
    if external_available:
        delta=model['holiday_improvement']
        text='The holiday-feature MAE change is undefined because the calendar-only error is zero.' if delta is None else f"Adding external holiday features {'improves' if delta>=0 else 'worsens'} MAE by {abs(delta):.2f}% versus calendar-only Ridge."
        add('External-feature contribution',text,'Validate across additional chronological holdouts before holiday promotion, product-availability or staffing decisions. A single holdout does not establish a holiday effect.')
        for group in groups:
            if group['count']:
                add(group['label'],f"{group['count']} observed dates; mean net recorded {target} {group['mean']:,.2f}."+(' Fewer than five observations: insufficient evidence for a reliable group comparison.' if group['insufficient'] else ''),
                    'Compare like-for-like weekdays and seasons with more history. Do not infer store closures, causal promotion effects, or Christmas Day demand.')
        if not any(row['is_holiday'] for row in model['train']):
            add('No training holiday-day observations','The training period contains no observed federal holiday dates. The holiday-indicator coefficient cannot learn a holiday-day effect from this sample.',
                'Collect genuine holiday-day observations; use proximity findings as exploratory planning context only.')
    else:
        add('External source unavailable','Holiday features, holiday comparisons and holiday-model predictions are withheld. Mean and calendar-only models use the same available holdout.',
            'Restore the source or a valid cached calendar before interpreting holiday relationships. No substitute dates have been generated.')
    return result


def forecast_charts(model,groups,target,external_available):
    result=[]
    def add(key,title,note,fig):
        fig=chart_style(fig)
        if key=='predictions':
            fig.update_layout(height=430,margin=dict(l=20,r=20,t=95,b=70),
                              legend=dict(orientation='h',x=0,y=1.02,xanchor='left',yanchor='bottom',font=dict(size=10)))
        result.append(dict(id=key,title=title,note=note,figure=json.loads(fig.to_json())))
    predictions=model['predictions']
    if predictions:
        fig=go.Figure()
        # Categorical dates avoid visually connecting the intentional gaps between windows.
        labels=[str(r['date']) for r in predictions]
        fig.add_scatter(name='Actual',x=labels,y=[r['actual'] for r in predictions],mode='markers',marker=dict(color='#17233c',size=7))
        for item in model['models']:
            fig.add_scatter(name=item['label'],x=labels,y=[r[item['key']] for r in predictions],mode='markers',marker=dict(size=6))
        fig.update_xaxes(type='category',title_text='Observed holdout date',nticks=8)
        fig.update_yaxes(title_text='Daily net '+target)
        add('predictions','Actual vs historical holdout predictions','Markers represent only observed dates. No continuous daily series or actual future forecasts are implied.',fig)
        errors=go.Figure()
        for metric in ('mae','rmse'):errors.add_bar(name=metric.upper(),x=[m['label'] for m in model['models']],y=[m[metric] for m in model['models']])
        errors.update_layout(barmode='group');errors.update_yaxes(title_text='Error in daily net '+target)
        add('errors','Model error comparison','Lower is better. All models are evaluated on identical holdout observations.',errors)
        fig=go.Figure(go.Scatter(x=labels,y=[r['residual'] for r in predictions],mode='markers',marker_color=PALETTE[1],
                                hovertemplate='%{x}<br>Actual − predicted: %{y:,.2f}<extra></extra>'))
        fig.add_hline(y=0,line_dash='dot');fig.update_xaxes(type='category',nticks=8);fig.update_yaxes(title_text='Actual − predicted')
        add('residuals','Prediction residuals','Holiday Ridge residuals when available; otherwise calendar-only Ridge. Signed residuals show under/over-prediction.',fig)
    if external_available and groups:
        fig=go.Figure(go.Bar(x=[g['label'] for g in groups],y=[g['mean'] for g in groups],
                    customdata=[[g['count'],'Insufficient (<5)' if g['insufficient'] else 'Exploratory'] for g in groups],marker_color=PALETTE[:3],
                    hovertemplate='%{x}<br>Mean: %{y:,.2f}<br>Observed dates: %{customdata[0]}<br>%{customdata[1]}<extra></extra>'))
        fig.update_yaxes(title_text='Mean daily net '+target)
        add('holiday-groups','Holiday proximity and observed demand','All joined dates; groups can differ in year, month and weekday. Fewer than five dates is insufficient evidence; associations are not causal.',fig)
    return result


def build_forecasting(engine,args,calendar_loader=None):
    with engine.connect() as connection:rows=[dict(r) for r in connection.execute(forecast_query(engine)).mappings()]
    options={name:sorted({r[name] for r in rows}) for name in ('region','department')}
    selected={name:one(args,name) for name in options};target=one(args,'target','units')
    if target not in ('units','spending'):raise FilterError('Choose net units or net spending.')
    for name,value in selected.items():
        if value and value not in options[name]:raise FilterError(f'The selected {name} is unavailable. Reset filters and retry.')
    matching=[r for r in rows if all(not value or r[name]==value for name,value in selected.items())]
    daily=aggregate_daily(matching);years=sorted({r['date'].year for r in daily})
    calendar=(calendar_loader or load_calendar)(years)
    try:joined=join_calendar(daily,calendar)
    except ValueError:
        calendar={**calendar,'available':False,'records':[],'message':'External calendar coverage does not bracket the observations. Holiday features withheld.'};joined=[dict(r) for r in daily]
    model=evaluate_models(joined,target,calendar['available'])
    groups=holiday_groups(joined,target) if calendar['available'] else []
    return dict(options=options,selected=selected,target=target,calendar=calendar,daily=joined,years=years,model=model,groups=groups,
                count=len(joined),record_count=len(matching),total_units=sum(r['units'] for r in daily),
                total_spending=sum((r['spending'] for r in daily),Decimal('0.00')),
                findings=findings(model,groups,calendar['available'],target),charts=forecast_charts(model,groups,target,calendar['available']),
                generated_at=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC'))
