import json, math, random
from pathlib import Path

def finite(x, positive=False):
    if isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or (x<=0 if positive else x<0):
        raise ValueError('Invalid numeric value')
    return float(x)

def severity(ratio):
    return round(100*max(0,min(1,math.log2(max(ratio,1))/2)),2)

def sigmoid(x):
    return 1/(1+math.exp(-max(-700,min(700,x))))

class NetworkEnvironment:
    def __init__(self, profile_path, seed=42):
        self.p=json.loads(Path(profile_path).read_text())
        p=self.p; self.rng=random.Random(seed)
        if p['schema_version']!='1.0' or p['scenario_provenance']!='assumed_not_learned': raise ValueError('Unsupported profile')
        self.ops=p['operations']; self.traces=p['traces_ms']; self.states=p['states']; self.state=p['initial_state']
        if not self.ops or len(set(self.ops))!=len(self.ops) or not self.traces: raise ValueError('Invalid operations/traces')
        for row in self.traces:
            if len(row)!=len(self.ops): raise ValueError('Invalid trace length')
            for x in row: finite(x,True)
        if len(self.states)!=len(set(self.states)) or self.state not in self.states: raise ValueError('Invalid states')
        if len(p['transition_matrix'])!=len(self.states): raise ValueError('Invalid transitions')
        for row in p['transition_matrix']:
            if len(row)!=len(self.states) or abs(sum(finite(x) for x in row)-1)>1e-8: raise ValueError('Invalid transitions')
        for s in self.states:
            finite(p['scenarios'][s]['multiplier'],True)
            if finite(p['scenarios'][s]['interruption_probability_per_request'])>1: raise ValueError('Invalid hazard')
        if p['controlled_delay_ms']!=1500 or not 0<finite(p['ewma_alpha'],True)<=1: raise ValueError('Invalid controlled/EWMA configuration')
        for op in self.ops:
            r=p['reference'][op]
            if not finite(r['min_ms'],True)<=finite(r['median_ms'],True)<=finite(r['max_ms'],True): raise ValueError('Invalid reference')
        for m in p['synthetic_models'].values():
            if len(m['coefficients'])!=4 or not all(math.isfinite(x) for x in m['coefficients']+[m['intercept']]): raise ValueError('Invalid coefficients')
    def begin_session(self, mode='emulation', state=None):
        if mode not in ('controlled','emulation','diagnostic'): raise ValueError('Invalid mode')
        if mode=='controlled':
            if state is not None: raise ValueError('Controlled mode cannot select stress state')
            return IntelligenceSession(self.p,mode,'controlled',None,random.Random(0))
        if state is not None and state not in self.states: raise ValueError('Invalid forced state')
        if state is None:
            self.state=self.rng.choices(self.states,weights=self.p['transition_matrix'][self.states.index(self.state)],k=1)[0]
        selected=state or self.state
        rng=random.Random(self.rng.getrandbits(64)); trace=list(rng.choice(self.traces))
        return IntelligenceSession(self.p,mode,selected,trace,rng)

class IntelligenceSession:
    def __init__(self,p,mode,state,trace,rng):
        self.p=p; self.mode=mode; self.state=state; self.trace=trace;self.rng=rng;self.index=0;self.ewma=None
    def next_request(self, deadline_ms=None):
        if deadline_ms is not None: deadline_ms=finite(deadline_ms,True)
        i=self.index; self.index+=1; ops=self.p['operations']; op=ops[i] if i<len(ops) else 'additional_menu'
        if self.mode=='controlled':
            return {'operation':op,'target_delay_ms':1500.,'scenario':'controlled','injected_interruption':False,'scenario_termination_risk':0.,'deadline_miss_expected':False,'provenance':'fixed_controlled_protocol'}
        cfg=self.p['scenarios'][self.state]; hazard=cfg['interruption_probability_per_request']
        base=self.trace[i] if i<len(ops) else self.rng.choice([x for row in self.p['traces_ms'] for x in row[1:]])
        target=base*cfg['multiplier']; deadline_miss=deadline_ms is not None and target>=deadline_ms
        return {'operation':op,'target_delay_ms':target,'scenario':self.state,'injected_interruption':self.rng.random()<hazard,'scenario_termination_risk':1. if deadline_miss else hazard,'deadline_miss_expected':deadline_miss,'provenance':'provisional_trace_plus_assumed_scenario' if i<len(ops) else 'supplementary_empirical_menu_sampling_plus_assumed_scenario'}
    def observe(self, request, actual_ms):
        actual=finite(actual_ms); target=finite(request['target_delay_ms'],True)
        if self.mode=='controlled':
            return {'response_delay_anomaly':None,'infrastructure_degradation':None,'scenario_termination_risk':0.,'target_timing_error_ms':actual-target,'status':'controlled_protocol; no anomaly comparison against empirical baseline'}
        op=request['operation'];r=self.p['reference'].get(op)
        if r is None:
            menu=[x for row in self.p['traces_ms'] for x in row[1:]];menu.sort();j=len(menu)//2;med=menu[j] if len(menu)%2 else (menu[j-1]+menu[j])/2;r={'median_ms':med,'max_ms':max(menu)}
        ratio=actual/r['median_ms'];a=self.p['ewma_alpha'];self.ewma=ratio if self.ewma is None else a*ratio+(1-a)*self.ewma
        return {'response_delay_anomaly':severity(ratio),'above_provisional_reference_max':actual>r['max_ms'],'delay_ratio':ratio,'infrastructure_degradation':severity(self.ewma),'ewma_ratio':self.ewma,'scenario_termination_risk':request['scenario_termination_risk'],'target_timing_error_ms':actual-target,'status':'engineering severity indices; not probabilities; risk conditional on assumed scenario only'}
    def synthetic_scores(self,response_delay_ms,signal_strength_anomaly,unexpected_ussd_response):
        delay=finite(response_delay_ms,True)
        if signal_strength_anomaly not in (0,1) or unexpected_ussd_response not in (0,1): raise ValueError('Binary flags required')
        if self.mode=='controlled': return {'status':'disabled_in_controlled_mode','scores':{}}
        x=math.log(delay/1000); features=[x,max(x,0),signal_strength_anomaly,unexpected_ussd_response];scores={}
        for k,m in self.p['synthetic_models'].items():
            if not m['validation_gate_pass'] or not m['delay_range_ms'][0]<=delay<=m['delay_range_ms'][1]: scores[k]=None
            else: scores[k]=sigmoid(m['intercept']+sum(a*b for a,b in zip(m['coefficients'],features)))
        return {'status':'synthetic contemporaneous co-occurrence only; not real attack or prospective risk','scores':scores}
