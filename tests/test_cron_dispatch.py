import unittest
from unittest.mock import Mock, patch

from pharmaleads.cron_dispatch import dispatch, main
from pharmaleads.isolation import RENDER_SERVICE_ID
from pharmaleads.render_jobs import ErroRender, RenderJobs


class TestCronDispatch(unittest.TestCase):
    def test_existing_job_prevents_new_job(self):
        client = Mock()
        client.ativos.return_value = [{'id': 'job-existing'}]
        self.assertEqual(dispatch(client), 0)
        client._api.assert_not_called()

    def test_isolated_job_limits_and_failure_propagation(self):
        for test, expected in ((False, 'CRON_MAX_CITIES=9'), (True, 'CRON_MAX_CITIES=1')):
            client = RenderJobs(RENDER_SERVICE_ID, 'fake')
            with patch.object(client, 'ativos', return_value=[]), patch.object(
                client, '_api', side_effect=[{'id': 'job-test'}, {'status': 'failed'}]
            ) as api:
                self.assertEqual(dispatch(client, test=test), 1)
                call = api.call_args_list[0]
                self.assertEqual(call.args[0], f'/services/{RENDER_SERVICE_ID}/jobs')
                payload = call.kwargs['dados']
                self.assertEqual(payload['planId'], 'plan-srv-008')
                self.assertIn(expected, payload['startCommand'])
                self.assertIn('CRON_DEPTH=2', payload['startCommand'])
                self.assertIn('CRON_CITY_SECONDS=180', payload['startCommand'])
                self.assertIn('pharmaleads.scraper_cron', payload['startCommand'])
                self.assertNotIn('fake', payload['startCommand'])

    def test_transient_poll_error_retries_without_retrying_post(self):
        client = RenderJobs(RENDER_SERVICE_ID, 'fake')
        with patch.object(client, 'ativos', return_value=[]), patch.object(
            client, '_api', side_effect=[{'id': 'job-1'}, ErroRender('timeout'), {'status': 'succeeded'}]
        ) as api, patch('pharmaleads.cron_dispatch.time.sleep') as sleep:
            self.assertEqual(dispatch(client), 0)
        self.assertEqual(api.call_count, 3)
        self.assertEqual(api.call_args_list[0].kwargs['metodo'], 'POST')
        sleep.assert_called_once_with(10)

    def test_disabled_does_not_access_render(self):
        with patch.dict('os.environ', {'CRON_DISPATCH_ENABLED': 'false'}), patch(
            'pharmaleads.cron_dispatch.RenderJobs'
        ) as client:
            self.assertEqual(main(), 0)
            client.assert_not_called()

    def test_ambiguous_creation_is_not_retried(self):
        client = Mock()
        client.ativos.return_value = []
        client._api.side_effect = OSError('network')
        with self.assertRaises(OSError):
            dispatch(client)
        self.assertEqual(client._api.call_count, 1)
