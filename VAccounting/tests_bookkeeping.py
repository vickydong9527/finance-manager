"""Run with python tests_bookkeeping.py; uses a temporary authenticated server."""
import unittest, tempfile, subprocess, sys, os, time, urllib.request, http.cookiejar, json, io, zipfile, base64
import xml.etree.ElementTree as ET
class BookkeepingTest(unittest.TestCase):
    def test_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=subprocess.Popen([sys.executable,'server.py','--port','8766'],env=dict(os.environ,VACCOUNTING_DB=tmp+'/test.db'),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                time.sleep(1)
                op=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
                def req(path,body=None):
                    return op.open(urllib.request.Request('http://127.0.0.1:8766/api'+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json','X-Requested-With':'vaccounting'})).read()
                req('/auth/setup',{'name':'Test','email':'test@example.com','password':'password123','company_name':'Test'})
                ac={a['code']:a['id'] for a in json.loads(req('/accounts'))}
                eid=json.loads(req('/expenses',{'date':'2026-11-28','amount':'12.34','account_id':ac['6080'],'pay_account_id':ac['1000'],'memo':'=safe 中文'}))['id']
                req('/attachments',{'entity':'expense','entity_id':eid,'filename':'receipt.txt','data':base64.b64encode(b'receipt').decode()})
                data=json.loads(req('/bookkeeping?start=2026-11-28&end=2026-11-28'))
                self.assertEqual(len(data),1); self.assertEqual(data[0]['notes'],'=safe 中文'); self.assertEqual(data[0]['cost'],12.34)
                self.assertEqual(json.loads(req('/bookkeeping?end=2026-11-27')),[])
                raw=req('/bookkeeping/export')
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    root=ET.fromstring(z.read('xl/worksheets/sheet2.xml')); self.assertIn('=safe 中文',''.join(root.itertext())); self.assertFalse(root.findall('.//{*}f'))
                with zipfile.ZipFile(io.BytesIO(req('/bookkeeping/export?format=zip'))) as z:
                    self.assertEqual(z.read(next(n for n in z.namelist() if n.startswith('receipts/'))),b'receipt'); self.assertIn('bookkeeping.xlsx',z.namelist())
            finally: p.terminate(); p.wait()
if __name__=='__main__': unittest.main()
