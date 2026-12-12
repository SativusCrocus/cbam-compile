"""Browser smoke test: python -m pip install playwright; python -m playwright install chromium."""
from pathlib import Path
from playwright.sync_api import sync_playwright
import os, json, threading
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from functools import partial
HERE=Path(__file__).resolve().parent
server=ThreadingHTTPServer(('127.0.0.1',0),partial(SimpleHTTPRequestHandler,directory=HERE))
threading.Thread(target=server.serve_forever,daemon=True).start()
base_url=f'http://127.0.0.1:{server.server_port}/'
with sync_playwright() as p:
    opts={'headless':True}
    if os.environ.get('CHROMIUM_PATH'): opts['executable_path']=os.environ['CHROMIUM_PATH']
    browser=p.chromium.launch(**opts)
    page=browser.new_page(viewport={'width':1440,'height':1050},accept_downloads=True)
    errors=[]; requests=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    page.on('request',lambda r:requests.append(r.url))
    page.goto(base_url+'index.html')
    assert '400.2' in page.locator('#eligibleMass').inner_text()
    base=page.locator('#defaultExposure').inner_text()
    page.select_option('#year','2027'); assert '435.2' in page.locator('#eligibleMass').inner_text(); assert base!=page.locator('#defaultExposure').inner_text()
    page.select_option('#hurdle','SOLO_VERIFICATION')
    page.fill('#supplierSearch','no match'); assert 'No matching' in page.locator('#supplierBody').inner_text()
    page.fill('#supplierSearch',''); page.click('#memoBtn'); assert page.locator('#textDialog').is_visible(); page.keyboard.press('Escape')
    for id in ['jsonBtn','xmlBtn','hedgeCsvBtn','sampleCsvBtn']:
        with page.expect_download() as info: page.click('#'+id)
        assert info.value.path().stat().st_size>0
        if id=='jsonBtn': assert json.loads(info.value.path().read_text())['type']=='illustrative-cbam-scenario'
        if id=='xmlBtn': assert 'officialDeclaration="false"' in info.value.path().read_text()
    page.click('#themeBtn'); assert page.locator('html').get_attribute('data-theme')=='light'; page.click('#themeBtn')
    header='eori,cn_code_8,country_of_origin,declaration_date,customs_procedure,net_mass_tonnes,supplier_name\n'
    def upload(name,body):
        page.locator('#fileInput').set_input_files({'name':name,'mimeType':'text/plain','buffer':body.encode()})
        page.wait_for_function("document.getElementById('uploadFeedback').textContent.length > 0")
    upload('local.csv',header+'DEMO,73181595,VN,2026-02-01,40,2,"<img src=x onerror=alert(1)>, supplier"\nDEMO,99999999,VN,2026-02-01,40,4,Unsupported\nDEMO,73181595,VN,2026-02-31,40,2,Invalid\n')
    assert '2.0 t' in page.locator('#eligibleMass').inner_text(); assert '1 unsupported' in page.locator('#dataQuality').inner_text(); assert '1 invalid' in page.locator('#dataQuality').inner_text(); assert page.locator('#supplierBody img').count()==0
    page.click('#resetBtn'); assert page.locator('#jsonBtn').is_disabled()
    upload('multi.csv',header+'A,73181595,VN,2026-02-01,40,2,A\nB,73181595,VN,2026-02-01,40,2,B\n'); assert 'one importer' in page.locator('#uploadFeedback').inner_text()
    page.click('#resetBtn'); upload('customs.xml','<Root><ImporterEORI>DEMO</ImporterEORI><DeclarationDate>2026-01-01</DeclarationDate><Position><CNCode>73181595</CNCode><CountryOfOrigin>VN</CountryOfOrigin><CustomsProcedure>40</CustomsProcedure><NetMassTonnes>4</NetMassTonnes></Position></Root>'); assert '4.0 t' in page.locator('#eligibleMass').inner_text()
    page.select_option('#year','2026'); page.select_option('#hurdle','SHARED_O3CI'); page.click('#sampleBtn'); page.evaluate('window.scrollTo(0,0)'); page.wait_for_timeout(500)
    if os.environ.get('SCREENSHOT_DIR'):
        page.screenshot(path=str(Path(os.environ['SCREENSHOT_DIR'])/'desktop.png'),full_page=True)
    page.set_viewport_size({'width':390,'height':844}); page.wait_for_timeout(300); assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    if os.environ.get('SCREENSHOT_DIR'): page.screenshot(path=str(Path(os.environ['SCREENSHOT_DIR'])/'mobile.png'),full_page=True)
    assert not errors,errors
    assert all(x.startswith((base_url,'blob:','data:')) for x in requests),requests
    browser.close()
server.shutdown()
print('PASS: sample scenarios, hurdle, filters, dialog, downloads, theme, CSV/XML ingestion, unsafe markup, invalid/unsupported rows, multi-EORI rejection, reset, mobile width, no remote requests or uncaught errors.')
