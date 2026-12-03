import unittest
from selforg.backends import parse_reply, ReplyParseError


class ProtocolV3Tests(unittest.TestCase):
    def test_tool_name_arguments_reason_frame(self):
        r = parse_reply('run_command\narguments\n{"argv":["ls"]}\nreason\nInspect the project')
        self.assertEqual((r.action, r.arguments, r.reason),
                         ("run_command", {"argv": ["ls"]}, "Inspect the project"))
        self.assertEqual(r.normalization, "tool_arguments_frame")

    def test_tool_name_with_plain_complete_arguments(self):
        r = parse_reply('run_python\n{"code":"print(1)"}')
        self.assertEqual(r.arguments, {"code": "print(1)"})

    def test_missing_container_with_nested_reason_is_mechanical(self):
        r = parse_reply('{"action":"send_message","arguments":{"to":"peer", "text":"hello", "reason":"handoff"}')
        self.assertEqual(r.arguments, {"to": "peer", "text": "hello"})
        self.assertEqual(r.reason, "handoff")
        self.assertIn("closed_containers", r.normalization)

    def test_required_reason_parameter_is_preserved(self):
        r = parse_reply('{"action":"spawn_agent","arguments":{"key":"p","reason":"test"}}')
        self.assertEqual(r.arguments["reason"], "test")

    def test_does_not_recover_unfinished_strings_values_or_arbitrary_prose(self):
        for text in ['', 'read_file', '{"action":"read_file","arguments":{"path":"unfinished',
                     '{"action":"read_file","arguments":{"path":',
                     'Please execute this:\n{"action":"run_command","arguments":{"argv":["ls"]}}',
                     'run_command\n{"argv":["ls"]}\nUnexpected additional instructions']:
            with self.assertRaises(ReplyParseError, msg=text):
                parse_reply(text)


if __name__ == '__main__':
    unittest.main()
