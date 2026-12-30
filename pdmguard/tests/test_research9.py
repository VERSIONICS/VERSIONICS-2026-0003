import copy,unittest
from pdmguard import ContractError,generate_fleet,run_pipeline
from pdmguard.experimental import generate_overlap_fleet,as_of_snapshot,simulate_review_queue

class ResearchContracts(unittest.TestCase):
    def test_generator_repeats_and_namespaces_are_disjoint(self):
        a=generate_overlap_fleet(4,seed=1,split='development');b=generate_overlap_fleet(4,seed=1,split='development')
        self.assertEqual(a,b);self.assertTrue(set(a.by_id()).isdisjoint(generate_overlap_fleet(4,seed=1,split='test').by_id()))
        self.assertEqual(generate_fleet(1).generation['generator_version'],'1.1.0')
    def test_missing_and_stale_abstain_without_synthetic_fill(self):
        for kw in (dict(missing_rate=1.),dict(stale_rate=1.)):
            f=generate_overlap_fleet(3,**kw)
            self.assertTrue(all(r['escalated'] for r in run_pipeline(f,'P5')))
    def test_arrival_cutoff_excludes_future_deliveries_and_keeps_input(self):
        f=generate_fleet(1,cycles=6);original=copy.deepcopy(f);events=[]
        for i,r in enumerate(f.assets[0].readings):
            events.append(dict(source_id=str(i),asset_id=r.asset_id,channel=r.channel,measurement_cycle=r.cycle,arrival_cycle=r.cycle+10))
        out=as_of_snapshot(f,events,arrival_cutoff=5)
        self.assertEqual(len(out.assets[0].readings),0);self.assertEqual(f,original)
        self.assertEqual(as_of_snapshot(f,events,arrival_cutoff=15).assets,f.assets)
        with self.assertRaises(ContractError):as_of_snapshot(f,events[:-1],arrival_cutoff=15)
    def test_arrival_time_precedence_and_duplicate_sources_rejected(self):
        f=generate_fleet(1,cycles=2);events=[dict(source_id=str(i),asset_id=r.asset_id,channel=r.channel,measurement_cycle=r.cycle,arrival_cycle=r.cycle) for i,r in enumerate(f.assets[0].readings)]
        events[-1]['arrival_cycle']=0
        with self.assertRaises(ContractError):as_of_snapshot(f,events,arrival_cutoff=2)
    def test_queue_conservation_backlog_service_cancel_and_replay(self):
        cases=[dict(case_id='a',arrival=0.,service=4.,cancel_at=2.),dict(case_id='b',arrival=1.,service=2.,cancel_at=None),dict(case_id='c',arrival=1.,service=1.,cancel_at=None)]
        r=simulate_review_queue(cases);self.assertEqual(r,simulate_review_queue(list(reversed(cases)))|{'input_sha256':r['input_sha256']})
        self.assertEqual(r['states'],{'a':'cancelled','b':'resolved','c':'resolved'})
        self.assertEqual(r['started'],{'a':0.,'b':2.,'c':4.})
        for e in r['ledger']:self.assertEqual(e['arrived'],sum(e[k] for k in ('waiting','in_service','resolved','cancelled')))
        partial=simulate_review_queue(cases,until=1.5);self.assertEqual(partial['states']['b'],'waiting')
    def test_queue_equal_time_cancel_and_capacity(self):
        cases=[dict(case_id=str(i),arrival=0.,service=1.,cancel_at=0. if i==0 else None) for i in range(4)]
        r=simulate_review_queue(cases,capacity=2)
        self.assertEqual(r['states']['0'],'cancelled');self.assertEqual(r['started']['3'],1.)
        with self.assertRaises(ContractError):simulate_review_queue(cases,capacity=True)
