#!/usr/bin/env python3
"""Test runner identity and artifact validation without credentials or GitHub writes."""
from copy import deepcopy
from pathlib import Path
import runpy
import unittest

C=runpy.run_path(str(Path(__file__).with_name('collect.py')))
A=runpy.run_path('packaging/apt/automation.py')


class FrozenInput(unittest.TestCase):
    def setUp(self):
        self.env={
            'SPACEWAR_BUILD_ID':'50001234567',
            'SPACEWAR_BUILD_HEAD':'a'*40,
            'SPACEWAR_BUILD_WORKFLOW_ID':'457987599',
            'SPACEWAR_BUILD_ARTIFACT_ID':'17093456789',
            'SPACEWAR_BUILD_ARTIFACT_SHA256':'a'*64,
            'SPACEWAR_BUILD_ARTIFACT_SIZE':'397449124'
        }
        self.p=C['pins'](self.env)
        self.workflow={'id':self.p['workflow'],'path':C['WORKFLOW']}
        self.repo={'id':C['REPO_ID'],'full_name':C['REPO']}
        self.run={'status':'completed','conclusion':'success','event':'push','head_sha':self.p['head'],
                  'head_branch':C['BRANCH'],'id':self.p['build'],'workflow_id':self.p['workflow'],
                  'path':C['WORKFLOW'],'repository':self.repo,'head_repository':self.repo,
                  'run_number':1}
        a={'id':self.p['artifact'],'name':'spacewar-apt-1','size_in_bytes':self.p['size'],
           'digest':'sha256:'+self.p['sha256'],'expired':False,
           'workflow_run':{'id':self.p['build'],'head_sha':self.p['head'],'head_branch':C['BRANCH'],
                           'repository_id':C['REPO_ID'],'head_repository_id':C['REPO_ID']}}
        self.artifacts={'total_count':1,'artifacts':[a]}

    def validate(self,run=None,workflow=None,arts=None,official=A['validate']):
        return C['validate_qa'](self.p,self.run if run is None else run,
                self.workflow if workflow is None else workflow,
                self.artifacts if arts is None else arts,official)

    def test_exact_provenance_passes_only_qa(self):
        self.assertEqual(self.validate()['id'],self.p['artifact'])
        with self.assertRaisesRegex(ValueError,'never admit'):
            self.validate(official=lambda *a: None)

    def test_metadata_rejects_fluctuating_or_missing_pins(self):
        self.assertEqual(len(self.p),6)
        for k in self.env:
            with self.subTest(missing=k),self.assertRaises(ValueError):
                C['pins']({n:v for n,v in self.env.items() if n!=k})
        for k,v in (('ID','0'),('ID','49975607627'),('HEAD',C['OLD_HEAD']),
                    ('ARTIFACT_ID',str(C['OLD_ID'])),('ARTIFACT_SIZE',str(2*1024**3)),
                    ('ARTIFACT_SHA256','b'*65),('WORKFLOW_ID','1;whoami')):
            with self.subTest(k=k,v=v),self.assertRaises(ValueError):
                C['pins']({**self.env,'SPACEWAR_BUILD_'+k:v})

    def test_foreign_runs_and_unsafe_triggers_refused(self):
        for k,v in (('status','in_progress'),('conclusion','failure'),('event','pull_request_target'),
                    ('head_sha','b'*40),('head_branch','main'),('id',1),('workflow_id',A['BUILD_ID']),
                    ('path','.github/workflows/spacewar.yml'),('repository',{'id':1,'full_name':C['REPO']}),
                    ('head_repository',{'id':C['REPO_ID'],'full_name':'fork/repo'})):
            with self.subTest(k=k),self.assertRaises(ValueError):
                self.validate(run={**self.run,k:v})
        with self.assertRaises(ValueError):
            self.validate(workflow={'id':self.p['workflow'],'path':'.github/workflows/apt.yml'})

    def test_wrong_download_and_ambiguities_refused(self):
        for k,v in (('id',1),('name','not-the-debs'),('size_in_bytes',1),
                    ('digest','sha256:'+'b'*64),('expired',True),
                    ('workflow_run',dict(self.artifacts['artifacts'][0]['workflow_run'],head_repository_id=1))):
            arts=deepcopy(self.artifacts);arts['artifacts'][0][k]=v
            with self.subTest(k=k),self.assertRaises(ValueError):
                self.validate(arts=arts)
        self.artifacts['total_count']=2
        with self.assertRaises(ValueError):
            self.validate()
        self.artifacts['artifacts']*=2
        with self.assertRaises(ValueError):
            self.validate()

    def test_historical_release_pin_and_mutants(self):
        r={'tag_name':'apt-'+str(C['OLD_SIGN_RUN']),'target_commitish':C['OLD_HEAD'],
           'draft':False,'prerelease':False,'assets':[]}
        for name,(aid,n,sha) in C['SIGNED_ASSETS'].items():
            r['assets'].append({'name':name,'id':aid,'size':n,'digest':'sha256:'+sha,'state':'uploaded'})
        C['inspect_published'](r)
        for k,v in (('draft',True),('prerelease',True),('target_commitish','b'*40),('tag_name','main')):
            with self.subTest(k=k),self.assertRaises(ValueError):
                C['inspect_published']({**r,k:v})
        r['assets'][0]['size']+=1
        with self.assertRaises(ValueError):
            C['inspect_published'](r)


if __name__=='__main__':
    unittest.main()
