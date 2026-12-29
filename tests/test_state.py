"""状态机单测。State machine unit tests."""

import unittest

from basalt_launcher.supervisor.state import ServerState, StateEvent, StateMachine


class StateMachineTest(unittest.TestCase):
    def test_initial_state(self):
        self.assertEqual(StateMachine().state, ServerState.STOPPED)

    def test_happy_path(self):
        events = []
        m = StateMachine(on_change=events.append)
        self.assertTrue(m.transition(ServerState.STARTING, "starting"))
        self.assertTrue(m.transition(ServerState.RUNNING, "load 42%"))
        self.assertEqual(events[-1], StateEvent(ServerState.RUNNING, "load 42%"))
        self.assertTrue(m.transition(ServerState.STOPPING))
        self.assertTrue(m.transition(ServerState.STOPPED))

    def test_guard_blocks_illegal(self):
        m = StateMachine()
        self.assertFalse(m.transition(ServerState.RUNNING))
        self.assertEqual(m.state, ServerState.STOPPED)
        m.transition(ServerState.STARTING)
        m.transition(ServerState.RUNNING)
        self.assertFalse(m.can(ServerState.STOPPED))
        self.assertFalse(m.transition(ServerState.STOPPED))
        self.assertEqual(m.state, ServerState.RUNNING)

    def test_failed_can_restart_or_stop(self):
        m = StateMachine()
        m.transition(ServerState.STARTING)
        m.transition(ServerState.FAILED, "boom")
        self.assertTrue(m.can(ServerState.STARTING))
        self.assertTrue(m.can(ServerState.STOPPING))


if __name__ == "__main__":
    unittest.main()

