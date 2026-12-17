# -*- coding: utf-8 -*-
"""打地鼠落地投影仪【动态】单款提交。类目=宠物玩具 17028968/95238。"""
import json, subprocess, time, math, os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
env = {}
for raw in (ROOT.parent/'.env.local').read_text(encoding='utf-8').splitlines():
    s = raw.strip()
    if s and not s.startswith('#') and '=' in s:
        k, v = s.split('=', 1); env[k.strip()] = v.strip().strip('"\'')
CID, KEY = env['LOTMI_CLIENT_ID'], env['LOTMI_API_KEY']
BASE = 'https://api-seller.lotmi.cn'

def api(ep, payload, timeout=120):
    tmp = Path(os.environ.get('TEMP','/tmp'))/'catprojector_submit.json'; tmp.parent.mkdir(exist_ok=True)
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    cmd = ['curl','-s','--max-time',str(timeout),'--noproxy','*','-X','POST',BASE+ep,
           '-H','Client-Id: '+CID,'-H','Api-Key: '+KEY,'-H','Content-Type: application/json',
           '--data-binary','@'+str(tmp)]
    out = (subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace').stdout or '').strip()
    if not out:
        out = (subprocess.run(['curl','-s','--max-time',str(timeout),'-X','POST',BASE+ep,
            '-H','Client-Id: '+CID,'-H','Api-Key: '+KEY,'-H','Content-Type: application/json',
            '--data-binary','@'+str(tmp)], capture_output=True, text=True, encoding='utf-8', errors='replace').stdout or '').strip()
    return out

def A(aid, val, did=0):
    return {"id":aid,"complex_id":0,"values":[{"value":str(val),"dictionary_value_id":did}]}

SKU = 'CAT-PROJECTOR-DYN'
D = ROOT/'products'/SKU
cfg = json.loads((D/'config.json').read_text(encoding='utf-8'))
urls = [l.split('|')[1] if '|' in l else l for l in (D/'pomf_urls.txt').read_text().splitlines() if l.strip()]
assert len(urls) == 10, 'URL数量不足: %s'%len(urls)
name, desc = cfg['name'], cfg['description']
main = urls[0]

# 富内容 11254：严格单板块 chess
rich = {"content":[{"widgetName":"raShowcase","type":"chess","blocks":[{
    "img":{"src":main,"srcMobile":main,"alt":"",
           "position":"to_the_edge","positionMobile":"to_the_edge","widthMobile":900,"heightMobile":1200},
    "imgLink":"",
    "title":{"items":[{"type":"text","content":name}],"size":"size4","align":"left","color":"color1"},
    "text":{"size":"size2","align":"left","color":"color1","items":[{"type":"text","content":desc}]},
    "reverse":False}]}],"version":0.3}
rich_str = json.dumps(rich, ensure_ascii=False, separators=(',',':'))
(D/'rich_content.json').write_text(json.dumps(rich, ensure_ascii=False, indent=2), encoding='utf-8')

attrs = [
    A(85,'Нет бренда',126745801),                  # 品牌（必填）
    A(8229,'Игрушка для животных',95238),           # 类型（必填）
    A(4958,'Для кошек',33754),                      # 适用动物（必填）
    A(8962,1),                                      # 一包件数（必填）
    A(5034,'Интерактивная',970889680),              # 玩具种类
    {"id":12923,"complex_id":0,"values":[
        {"value":"для активных игр и тренировок","dictionary_value_id":970973914},
        {"value":"для самостоятельных игр","dictionary_value_id":970973913}]},
    A(12981,'светящаяся',970977941),                # 特点：发光
    A(4967,'Пластик',62015),                        # 材质
    A(10096,'белый',61571),                         # 颜色
    A(10097,cfg['color_name']),                     # 颜色名称
    A(4389,'Китай',90296),                          # 产地
    A(10400,'1 год',970716397),                     # 质保
    A(9070,'false'),                                # 非18+
    A(4383,cfg['weight_g']),                        # 商品重量 g
    A(4497,350),                                    # 含包装重量 g
    A(6610,115), A(6605,110), A(6606,120),          # 长/宽/高 mm
    A(4384,'Проектор-игрушка, адаптер питания, инструкция'),
    A(4180,name), A(4191,desc),
    A(23171,' '.join(cfg['tags'])),
    A(9024,SKU), A(23249,1), A(23536,'false'),
    A(11254,rich_str),                              # 富内容（单板块）
]
ids = [a['id'] for a in attrs]
assert len(ids)==len(set(ids)), '属性ID重复: %s'%ids

p = cfg['pricing']
item = {
    'offer_id':SKU,'name':name,
    'description_category_id':17028968,'type_id':95238,
    'dimension_unit':'cm','weight_unit':'g',
    'depth':math.ceil(p['L']),'width':math.ceil(p['W']),'height':math.ceil(p['H']),'weight':cfg['weight_g'],
    'price':cfg['price'],'old_price':'0','min_price':'0','currency_code':'CNY',
    'images':urls,'primary_image':main,'color_image':main,
    'attributes':attrs,
}

tid=None
for attempt in range(5):
    out=api('/v3/product/import', {'items':[item]})
    print('import#%d len=%d %s'%(attempt,len(out),out[:220]),flush=True)
    if out:
        try:
            tid=json.loads(out)['result']['task_id']; break
        except Exception: pass
    time.sleep(6)
if not tid:
    print('NO TASK_ID'); raise SystemExit(1)
for i in range(20):
    time.sleep(2)
    st=api('/v1/product/import/info', {'task_id':tid})
    try:
        it=json.loads(st)['result']['items'][0]
        print('status=%s pid=%s errors=%s'%(it.get('status'),it.get('product_id'),it.get('errors')),flush=True)
        if it.get('status')=='imported':
            (D/'product_id.txt').write_text(str(it.get('product_id')),encoding='utf-8')
            print('PID',it.get('product_id')); break
        if it.get('status') in ('error','failed'):
            print('FAILED',it.get('errors')); break
    except Exception as e:
        print('poll',str(e)[:80],st[:120],flush=True)