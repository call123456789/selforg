import asyncio, json, os, tempfile, unittest
from pathlib import Path
from selforg.backends import BackendError, NativeBackend, SYSTEM_PROMPT, build_backend, parse_reply, _json_result

class BackendTests(unittest.TestCase):
    def test_strict_reply(self):
        self.assertEqual(parse_reply('```json\n{"action":"wait","arguments":{}}\n```').action, 'wait')
        for text in ('prefix {"action":"x"}', '{"action":2}', '{"action":"x"}'):
            with self.assertRaises(BackendError): parse_reply(text)

    def test_native_argv(self):
        codex=NativeBackend('codex').argv(Path('/tmp'))
        self.assertLess(codex.index('--ask-for-approval'),codex.index('exec'))
        self.assertIn('-',codex)
        self.assertIn('--no-session-persistence',NativeBackend('claude').argv(Path('/tmp')))
        pi=NativeBackend('pi').argv(Path('/tmp'))
        self.assertIn('--no-tools',pi)
        for flag in ('--no-skills','--no-prompt-templates','--no-context-files','--no-mcp'):
            self.assertIn(flag,pi)
        self.assertEqual(pi[pi.index('--system-prompt')+1],SYSTEM_PROMPT)
        self.assertNotIn('selforg',SYSTEM_PROMPT.lower())

    def test_pi_retry_error_then_success(self):
        raw='\n'.join((
            json.dumps({'type':'message_end','message':{'role':'assistant','stopReason':'error','errorMessage':'temporary fetch connection error'}}),
            json.dumps({'type':'message_end','message':{'role':'assistant','stopReason':'stop','content':[{'type':'text','text':'{"action":"continue","arguments":{}}'}],'usage':{'input':7,'output':2}}}),
        ))
        result,usage=_json_result(raw,'pi')
        self.assertEqual(parse_reply(result).action,'continue')
        self.assertEqual(usage,{'input':7,'output':2})

    def test_pi_final_connection_failure_is_safe(self):
        raw=json.dumps({'type':'message_end','message':{'role':'assistant','stopReason':'error','errorMessage':'fetch failed: connection reset, token=SECRET'}})
        with self.assertRaisesRegex(BackendError,'Pi reported connection error') as raised:
            _json_result(raw,'pi')
        self.assertNotIn('SECRET',str(raised.exception))
        self.assertNotIn('connection reset',str(raised.exception))

    def test_pi_large_partial_updates_then_short_final(self):
        async def go():
            with tempfile.TemporaryDirectory() as td:
                root=Path(td); fake=root/'pi-fake'
                fake.write_text('''#!/usr/bin/env python3
import json,sys
sys.stdin.read()
partial={'type':'message_update','message':{'role':'assistant','content':[{'type':'text','text':'x'*300000}]}}
for _ in range(8): print(json.dumps(partial))
print(json.dumps({'type':'message_end','message':{'role':'assistant','stopReason':'stop','content':[{'type':'text','text':'{"action":"ok","arguments":{}}'}],'usage':{'input':1,'output':2}}}))
''')
                fake.chmod(0o755)
                reply=await NativeBackend('pi',str(fake),timeout_seconds=5).decide('prompt',root)
                self.assertEqual(reply.action,'ok')
                self.assertEqual(reply.usage['output_tokens'],2)
        asyncio.run(go())

    def test_native_fake_executable_end_to_end(self):
        async def go():
            with tempfile.TemporaryDirectory() as td:
                root=Path(td)
                fake=root/'fake'; fake.write_text('''#!/usr/bin/env python3
import os,sys,json
kind=os.environ['FAKE_KIND']
p=sys.stdin.read(); assert 'PROMPT_MARKER_42' in p
if kind=='codex':
 print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'{"action":"codex","arguments":{}}'}}))
 print(json.dumps({'type':'turn.completed','usage':{'input_tokens':12,'output_tokens':3}}))
elif kind=='claude': print(json.dumps({'type':'result','result':'{"action":"claude","arguments":{}}','usage':{'input_tokens':8,'output_tokens':2}}))
else: print(json.dumps({'type':'message_end','message':{'role':'assistant','content':[{'type':'text','text':'{"action":"pi","arguments":{}}'}],'usage':{'input':4,'output':1,'cacheRead':2,'cacheWrite':3}}}))
'''); fake.chmod(0o755)
                for kind,expected,usage in [('codex','codex',{'input_tokens':12,'output_tokens':3}),('claude','claude',{'input_tokens':8,'output_tokens':2}),('pi','pi',{'input_tokens':9,'output_tokens':1,'cache_read_input_tokens':2,'cache_creation_input_tokens':3})]:
                    os.environ['FAKE_KIND']=kind
                    try: result=await NativeBackend(kind,str(fake),timeout_seconds=2).decide('PROMPT_MARKER_42',root)
                    except Exception as exc: raise AssertionError(f"fake {kind} did not consume prompt") from exc
                    self.assertEqual(result.action,expected); self.assertEqual(result.usage,usage)
                os.environ['FAKE_KIND']='bad'
                fake.write_text('#!/usr/bin/env python3\nimport json\nprint(json.dumps({"type":"result","is_error":True,"result":"{\\"action\\":\\"x\\"}"}))\n'); fake.chmod(0o755)
                with self.assertRaisesRegex(BackendError,'failed result'): await NativeBackend('claude',str(fake)).decide('x',root)
                fake.write_text('#!/usr/bin/env python3\nprint("x"*3000000)\n'); fake.chmod(0o755)
                with self.assertRaisesRegex(BackendError,'output exceeded'): await NativeBackend('pi',str(fake)).decide('x',root)
        asyncio.run(go())

    def test_timeout_must_be_finite(self):
        for value in (float('nan'),float('inf'),float('-inf'),0,-1):
            with self.assertRaises(BackendError): build_backend({'type':'pi','timeout_seconds':value})

    def test_command_fake_timeout_and_invalid_output(self):
        async def go():
            with tempfile.TemporaryDirectory() as td:
                root=Path(td); f=root/'cmd'; f.write_text('#!/usr/bin/env python3\nimport sys\nsys.stdin.read();print("{\\"action\\":\\"ok\\",\\"arguments\\":{}}")\n'); f.chmod(0o755)
                self.assertEqual((await build_backend({'type':'command','argv':[str(f)]}).decide('ctx',root)).action,'ok')
                f.write_text('#!/usr/bin/env python3\npass\n'); f.chmod(0o755)
                with self.assertRaisesRegex(BackendError,'closed its input'):
                    await build_backend({'type':'command','argv':[str(f)]}).decide('x'*2_000_000,root)
                f.write_text('#!/usr/bin/env python3\nimport time;time.sleep(5)\n'); f.chmod(0o755)
                with self.assertRaisesRegex(BackendError,'timed out'): await build_backend({'type':'command','argv':[str(f)],'timeout_seconds':.05}).decide('x',root)
        asyncio.run(go())

if __name__=='__main__': unittest.main()
