"""Behavioral tests for research history, feedback routing and compatibility."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from study_arca.cycle import (SCHEMA, apply_records, capture, cycle_status, init_cycle,
                      ledger_path, load_cycle, validate, writer)
from study_arca.evidence import lint_project
from study_arca.project import ProjectError, new_project


class ResearchCycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.p = new_project('cycle', root=self.tmp.name, git=False, workflow='cycle')
        (self.p/'brief/approval.md').write_text('User approves this scoped research.', encoding='utf-8')
        capture(self.p, 'brief/approval.md', 'a-approval', 'Approval record')
        self.agreement = dict(id='b1', type='agreement', question='Which evidence is missing?',
                              purpose='Coverage audit', audience='Researcher', scope='Existing sources',
                              out_of_scope=['Complete market coverage'], as_of='2026-10-26',
                              acceptance=['Account for every listed category'], status='approved',
                              approval=dict(actor='user', statement='Approved', artifact='a-approval'))
        apply_records(self.p, [self.agreement, dict(id='q1', type='question', agreement='b1', text='Coverage?'),
                               dict(id='r1', type='round', agreement='b1', questions=['q1'], trigger='User feedback')])

    def feedback(self):
        apply_records(self.p, [dict(id='d1', type='discussion', round='r1', questions=['q1'], author='user',
                                   feedback='Check the gaps', materials=['a-approval'], disposition='follow_up'),
                               dict(id='t1', type='action', round='r1', question='q1', discussion='d1',
                                    domain='research', task='Check source table', owner='researcher'),
                               dict(id='t2', type='action', round='r1', question='q1', discussion='d1',
                                    domain='analysis', task='Compare coverage', owner='researcher')])

    def finish(self):
        self.feedback()
        apply_records(self.p, [dict(id='o1', type='outcome', action='t1', status='done', summary='Checked', materials=['a-approval']),
                               dict(id='o2', type='outcome', action='t2', status='deferred', summary='Unavailable', reason='Needs external data', materials=['a-approval']),
                               dict(id='ans1', type='answer', round='r1', question='q1', status='insufficient', summary='Not established', materials=['a-approval'], limitations=['Missing primary source']),
                               dict(id='end1', type='round_close', round='r1', summary='Bounded audit ended', unresolved=['External data missing'])])

    def test_cli_default_and_stale_answer_status(self):
        from study_arca.cli import build_parser
        self.assertEqual(build_parser().parse_args(['new', 'sample']).workflow, 'cycle')
        apply_records(self.p, dict(id='ans1', type='answer', round='r1', question='q1', status='answered', summary='Initial', materials=['a-approval'], limitations=[]))
        self.feedback()
        self.assertEqual(cycle_status(self.p)['rounds'][0]['questions'][0]['answer'], 'needs_update')

    def test_new_cycle_and_legacy_both_lint(self):
        self.assertFalse((self.p/'_dev').exists())
        self.assertFalse(lint_project(self.p).errors)
        legacy = new_project('legacy', root=self.tmp.name, git=False)
        original = (legacy/'project.json').read_bytes()
        init_cycle(legacy)
        self.assertEqual(original, (legacy/'project.json').read_bytes())
        self.assertFalse(lint_project(legacy).errors)

    def test_feedback_fans_out_and_missing_evidence_stays_explicit(self):
        self.finish()
        status = cycle_status(self.p)
        self.assertEqual([x['status'] for x in status['actions']], ['done', 'deferred'])
        self.assertEqual(status['rounds'][0]['status'], 'closed')
        self.assertEqual(status['rounds'][0]['questions'][0]['answer'], 'insufficient')

    def test_batch_is_atomic_on_invalid_tail(self):
        before = ledger_path(self.p).read_bytes()
        with self.assertRaises(ProjectError):
            apply_records(self.p, [dict(id='q2', type='question', agreement='b1', text='Another?'),
                                   dict(id='r2', type='round', agreement='missing', questions=['q2'], trigger='invalid')])
        self.assertEqual(before, ledger_path(self.p).read_bytes())

    def test_unapproved_scope_cannot_start_round(self):
        draft = dict(self.agreement, id='b2', supersedes='b1', change_reason='Expand', status='draft')
        draft.pop('approval')
        apply_records(self.p, draft)
        with self.assertRaises(ProjectError):
            apply_records(self.p, [dict(id='q2', type='question', agreement='b2', text='New scope'),
                                   dict(id='r2', type='round', agreement='b2', questions=['q2'], trigger='Not approved')])

    def test_missing_user_approval_rejected(self):
        revised = dict(self.agreement, id='b2', supersedes='b1', change_reason='Expand')
        revised.pop('approval')
        with self.assertRaises(ProjectError):
            apply_records(self.p, revised)

    def test_revision_keeps_old_round_and_presentation_binding(self):
        self.finish()
        revised = dict(self.agreement, id='b2', supersedes='b1', change_reason='New scope')
        apply_records(self.p, revised)
        presentation = dict(id='p1', type='presentation', round='r1', agreement='b1', content='a-approval',
                            layout='a-approval', output='a-approval', preview='a-approval', renderer='test',
                            visual_review=dict(status='pending'))
        apply_records(self.p, presentation)
        self.assertEqual(load_cycle(self.p)['records'][-1]['agreement'], 'b1')
        wrong = dict(presentation, id='p2', agreement='b2')
        with self.assertRaises(ProjectError):
            apply_records(self.p, wrong)

    def test_cannot_close_with_open_task_or_stale_answer(self):
        self.feedback()
        apply_records(self.p, dict(id='ans1', type='answer', round='r1', question='q1', status='answered', summary='Old answer', materials=['a-approval'], limitations=[]))
        close = dict(id='end1', type='round_close', round='r1', summary='Closing', unresolved=[])
        with self.assertRaises(ProjectError):
            apply_records(self.p, close)
        apply_records(self.p, [dict(id='o1', type='outcome', action='t1', status='done', summary='New evidence', materials=['a-approval']),
                               dict(id='o2', type='outcome', action='t2', status='done', summary='New analysis', materials=['a-approval'])])
        with self.assertRaisesRegex(ProjectError, '最新工作'):
            apply_records(self.p, close)

    def test_cross_round_action_rejected(self):
        self.feedback()
        apply_records(self.p, dict(id='r2', type='round', agreement='b1', questions=['q1'], trigger='Second round'))
        with self.assertRaises(ProjectError):
            apply_records(self.p, dict(id='bad', type='action', round='r2', question='q1', discussion='d1', domain='research', task='Crossed', owner='test'))

    def test_visual_pass_requires_viewed_and_reviewer(self):
        self.finish()
        with self.assertRaises(ProjectError):
            apply_records(self.p, dict(id='p1', type='presentation', round='r1', agreement='b1', content='a-approval', layout='a-approval', output='a-approval', preview='a-approval', renderer='test', visual_review=dict(status='passed', viewed=False)))

    def test_artifact_mutation_detected_and_original_is_independent(self):
        (self.p/'brief/approval.md').write_text('Working file changed', encoding='utf-8')
        self.assertFalse(lint_project(self.p).errors)
        frozen = self.p/load_cycle(self.p)['records'][0]['path']
        frozen.write_text('Tampered', encoding='utf-8')
        self.assertTrue(any('哈希' in e for e in lint_project(self.p).errors))

    def test_unknown_schema_and_malformed_references(self):
        data = load_cycle(self.p)
        data['schema'] = 'future/99'
        self.assertTrue(validate(self.p, data))
        for field, value in [('action', []), ('status', {}), ('materials', 3)]:
            record = dict(id='bad', type='outcome', action='t1', status='done', summary='x', materials=['a-approval'])
            record[field] = value
            with self.assertRaises(ProjectError):
                apply_records(self.p, record)

    def test_duplicate_history_and_writer_lock(self):
        before = ledger_path(self.p).read_bytes()
        with self.assertRaises(ProjectError):
            apply_records(self.p, self.agreement)
        with writer(self.p):
            with self.assertRaises(ProjectError):
                apply_records(self.p, dict(id='q2', type='question', agreement='b1', text='New'))
        self.assertEqual(before, ledger_path(self.p).read_bytes())

    def test_capture_cannot_escape_project(self):
        external = Path(self.tmp.name)/'outside.txt'
        external.write_text('outside')
        with self.assertRaises(ProjectError):
            capture(self.p, str(external), 'outside', 'Outside')

    def test_closed_round_rejects_late_work(self):
        self.finish()
        with self.assertRaises(ProjectError):
            apply_records(self.p, dict(id='late', type='discussion', round='r1', questions=['q1'], author='user', feedback='Late', materials=['a-approval'], disposition='no_change', rationale='Info'))


if __name__ == '__main__':
    unittest.main()
