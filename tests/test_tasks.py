"""Run from the repo root with PYTHONPATH=aliexpress_coins python -m unittest discover -s tests."""
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import app


class TaskListTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.run_state = {"earned": [], "completes": []}
        self.page = MagicMock()
        self.page.goto = AsyncMock()
        self.page.wait_for_timeout = AsyncMock()
        self.drawer = self.page.get_by_text.return_value.filter.return_value.first
        self.drawer.is_visible = AsyncMock(return_value=True)
        self.drawer.click = AsyncMock()
        self.task = {"taskId": 1, "mainTitle": "View Super discounts"}

    def deliver(self, *args, **kwargs):
        self.run_state["tasks"] = [{"materials": [self.task]}]

    async def test_auto_loaded_list(self):
        self.page.goto.side_effect = self.deliver
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.drawer.click.assert_not_awaited()

    async def test_lazy_list(self):
        self.assertRegex("Earn more coins", app.EARN_MORE_RE)
        self.drawer.click.side_effect = self.deliver
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.drawer.click.assert_awaited_once()

    async def test_slow_inline_request_then_drawer_on_next_visit(self):
        def navigate(*args, **kwargs):
            if self.page.goto.await_count == 1:
                event, listener = self.page.on.call_args.args
                self.assertEqual(event, "request")
                listener(MagicMock(url="https://acs.aliexpress.com/h5/mtop.aliexpress.interactive.task.delivery.query/1.0/"))

        def advance(ms):
            if self.page.wait_for_timeout.await_count == 8:
                self.deliver()

        self.page.goto.side_effect = navigate
        self.page.wait_for_timeout.side_effect = advance
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.drawer.click.assert_not_awaited()
        self.page.remove_listener.assert_called_once_with(*self.page.on.call_args.args)

        self.drawer.click.side_effect = self.deliver
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.drawer.click.assert_awaited_once()
        self.assertEqual(self.page.wait_for_timeout.await_count, 12)

    async def test_inline_without_drawer(self):
        self.drawer.is_visible.return_value = False

        def advance(ms):
            if self.page.wait_for_timeout.await_count == 10:
                self.deliver()

        self.page.wait_for_timeout.side_effect = advance
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.drawer.click.assert_not_awaited()

    async def test_empty_response_is_valid(self):
        def empty(*args, **kwargs):
            self.run_state["tasks"] = []

        self.page.goto.side_effect = empty
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [])
        self.drawer.click.assert_not_awaited()

    async def test_replaced_button(self):
        def click(*args, **kwargs):
            if self.drawer.click.await_count == 1:
                raise app.PlaywrightError("detached")
            self.deliver()

        self.drawer.click.side_effect = click
        self.assertEqual(await app.load_task_list(self.page, self.run_state), [self.task])
        self.assertEqual(self.drawer.click.await_count, 2)

    async def test_missing_response_reports_error(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "SEEN_FILE", tmp + "/seen"), \
                patch.object(app, "load_status", return_value={}), patch.object(app, "save_tasks") as save:
            await app.run_tasks(None, self.page, self.run_state)
        self.assertEqual(self.drawer.click.await_count, 2)
        self.assertEqual(save.await_args.kwargs["status"], "error")
        self.assertIn("did not load", save.await_args.kwargs["detail"])

    async def run_repeated_task(self, progress):
        task = dict(self.task, type=0, materialUrl="https://m.aliexpress.com/", timesLimit=3)
        deliveries = [[dict(task, timesJoined=n)] for n in progress]
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "SEEN_FILE", tmp + "/seen"), \
                patch.object(app, "load_task_list", side_effect=deliveries), \
                patch.object(app, "do_task") as tap:
            result = await app.do_tasks(None, self.page, self.run_state)
        return tap.await_count, result

    async def test_three_required_visits(self):
        count, result = await self.run_repeated_task([0, 1, 2, 3])
        self.assertEqual(count, 3)
        self.assertEqual(result["done"], ["View Super discounts"])

    async def test_retry_limit_without_progress(self):
        count, result = await self.run_repeated_task([0, 1, 1, 1])
        self.assertEqual(count, 3)
        self.assertEqual(result["failed"], ["View Super discounts"])
