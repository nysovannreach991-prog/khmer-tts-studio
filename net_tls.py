"""HTTPS របស់ urllib ប្រើបញ្ជី CA របស់ certifi ជាមុន — រួចទើបបញ្ជីរបស់ Windows។

កុំព្យូទ័រខ្លះ (Windows ទើបដំឡើង / មិនដែល Update) មាន certificate ចាស់ផុតកំណត់ក្នុង Windows store
ហើយ Python យកវាមកផ្ទៀង → "CERTIFICATE_VERIFY_FAILED: certificate has expired" ទោះ server ត្រឹមត្រូវក៏ដោយ
(Relay / GitHub ប្រើ Let's Encrypt)។ certifi មកជាមួយ edge-tts ហើយមាន root ថ្មីៗ។
បើ certifi ផ្ទៀងមិនជាប់ (ឧ. Antivirus / Proxy របស់ក្រុមហ៊ុនដាក់ certificate ផ្ទាល់ខ្លួនក្នុង Windows) → សាកម្តងទៀតដោយ Windows store។
import ឯកសារនេះម្តង គឺគ្រប់ urllib.request.urlopen ក្នុងកម្មវិធីប្រើវា។
"""
import http.client
import ssl
import urllib.error
import urllib.request

_installed = False


def _certifi_context():
    import certifi
    return ssl.create_default_context(cafile=certifi.where())


class _Handler(urllib.request.HTTPSHandler):
    def __init__(self, first):
        super().__init__()
        self._first = first

    def https_open(self, req):
        try:
            return self.do_open(http.client.HTTPSConnection, req, context=self._first)
        except urllib.error.URLError as e:
            if not isinstance(e.reason, ssl.SSLCertVerificationError):
                raise
        return self.do_open(http.client.HTTPSConnection, req, context=ssl.create_default_context())


def install():
    """ដំឡើងម្តង · គ្មាន certifi → ទុក urllib ដូចដើម"""
    global _installed
    if _installed:
        return True
    try:
        ctx = _certifi_context()
    except Exception:  # noqa: BLE001
        return False
    urllib.request.install_opener(urllib.request.build_opener(_Handler(ctx)))
    _installed = True
    return True


install()
