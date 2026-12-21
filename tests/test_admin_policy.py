"""Cross-component contracts for the setup approval path."""
import re
from pathlib import Path
import unittest

from tools import audio_elevation


BASE = Path(__file__).resolve().parents[1] / 'packaging'
ADMIN = (BASE / 'SetupAdmin.cs').read_text(encoding='utf-8-sig')
WIZARD = (BASE / 'SetupWizard.cs').read_text(encoding='utf-8-sig')


class AdminPolicyTests(unittest.TestCase):
    def test_parent_and_worker_agree_on_fields_and_assembly(self):
        config = WIZARD.split('AdminCall("configure",json.Serialize(new{', 1)[1].split('}', 1)[0]
        fields = {item.partition('=')[0].strip() for item in config.split(',')}
        policy = ADMIN.split('static void CheckConfiguration', 1)[1].split('config["destination"]', 1)[0]
        self.assertEqual(fields, set(re.findall(r'(?:Flag|Required)\(config,"(\w+)"\)', policy)))
        self.assertIn('config.Count!=' + str(len(fields)), policy)
        self.assertIn('string worker=Assembly.GetExecutingAssembly().Location', WIZARD)
        self.assertNotIn('setup-admin.exe', WIZARD)
        self.assertIn('WorkingDirectory=Environment.SystemDirectory', WIZARD)
        self.assertIn('GetWindowThreadProcessId', ADMIN)
        self.assertIn('GetNamedPipeServerProcessId', ADMIN)
        self.assertIn('GetNamedPipeClientProcessId', WIZARD)

    def test_machine_engine_is_extracted_once_by_approved_worker(self):
        self.assertIn('if(allUsers)AdminCall("prepare","")', WIZARD)
        self.assertIn('else ExtractEngine(payload)', WIZARD)
        self.assertIn('extract(Path.Combine(stage.Root,EngineName)', ADMIN)
        self.assertIn('if(!prepared||engineUsed)', ADMIN)
        self.assertIn('GetManifestResourceStream("engine.sha256")', WIZARD)
        self.assertIn('SetAccessRuleProtection(true,false)', ADMIN)
        self.assertIn('SendLog(writer,stage)', ADMIN)
        self.assertIn('ReceiveEngineLog()', WIZARD)

    def test_machine_log_copy_failure_cannot_supply_recovery_evidence(self):
        self.assertIn('adminLogComplete=ReceiveEngineLog()', WIZARD)
        self.assertIn('if(!adminLogComplete)engineLog=null', WIZARD)
        copy = WIZARD.split('static bool DrainEngineLog', 1)[1].split('void RelayAudioRequests', 1)[0]
        self.assertIn('if(left<0)throw new InvalidDataException', copy)
        self.assertIn('if(count<=0)throw new EndOfStreamException', copy)
        self.assertLess(copy.index('left-=count'), copy.index('if(!complete)continue'))
        self.assertIn('DisposeTransport(adminWriter)', WIZARD)

    def test_vendor_verification_precedes_start(self):
        code = ADMIN.split('static int InstallVendor', 1)[1].split('const string EngineName', 1)[0]
        self.assertIn('Resource("vendor-files.json")', code)
        self.assertLess(code.index('input.CopyTo(output)'), code.index('sha.ComputeHash(output)'))
        self.assertLess(code.index('sha.ComputeHash(output)'), code.index('Run(Path.Combine(vendor,exe)'))
        self.assertIn('Path.Combine(stage.Root,"VB-CABLE")', code)

    def test_alias_policy_and_no_python_entry_point(self):
        approved = ADMIN.split('bool alias=Array.IndexOf(new[]{', 1)[1].split('}', 1)[0]
        self.assertEqual(set(re.findall(r'"([^"]+)"', approved)), audio_elevation.ALIASES)
        self.assertIn('item.new_description==original.description', ADMIN)
        self.assertFalse(hasattr(audio_elevation, 'run_elevated'))
        self.assertFalse(hasattr(audio_elevation, 'rename_transaction'))
