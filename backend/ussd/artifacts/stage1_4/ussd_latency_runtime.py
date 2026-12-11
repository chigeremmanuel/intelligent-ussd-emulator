import json
import math
import random
from pathlib import Path

class USSDLatencySession:
    def __init__(self, profile_path, mode='controlled', timeout_seconds=30, seed=None, scenario='baseline_replay'):
        p=json.loads(Path(profile_path).read_text())
        if p['units']!='ms' or p['model_type']!='empirical_session_replay': raise ValueError('Unsupported model')
        if timeout_seconds not in p['controlled_mode']['user_timeout_seconds']: raise ValueError('Unsupported timeout')
        if mode not in ('controlled','emulation'): raise ValueError('Unsupported mode')
        if scenario not in p['stress_scenarios']: raise ValueError('Unknown scenario')
        if mode=='controlled' and scenario!='baseline_replay': raise ValueError('Stress scenarios prohibited in controlled mode')
        self.operations=p['operation_order']
        self.trace=random.Random(seed).choice(p['traces_ms'])
        if len(self.trace)!=len(self.operations) or not all(math.isfinite(x) and x>0 for x in self.trace): raise ValueError('Invalid trace')
        self.factor=p['stress_scenarios'][scenario]['multiplier']
        if not math.isfinite(self.factor) or self.factor<=0: raise ValueError('Invalid scenario multiplier')
        self.mode=mode
        self.fixed_ms=p['controlled_mode']['response_delay_ms']
        self.timeout_ms=timeout_seconds*1000
        self.index=0
    def next_delay_ms(self, operation):
        if self.index>=len(self.operations): raise IndexError('Trace exhausted; define a separate scenario')
        if operation!=self.operations[self.index]: raise ValueError('Unexpected operation order')
        delay=self.fixed_ms if self.mode=='controlled' else self.trace[self.index]*self.factor
        self.index+=1
        return delay
    def expired(self, prompt_visible_ms, input_received_ms):
        if input_received_ms<prompt_visible_ms: raise ValueError('Input precedes prompt')
        return input_received_ms-prompt_visible_ms>=self.timeout_ms
