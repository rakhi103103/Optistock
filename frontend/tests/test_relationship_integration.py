"""End-to-end tenant-scoped integration regression using isolated fake persistence."""
import os
import sys
sys.path.insert(0, os.getcwd())
import types
import tempfile
import json
import uuid
from pathlib import Path
import pandas as pd

class Expr:
    def __init__(self, name): self.name=name
    def __eq__(self, other): return lambda obj: getattr(obj,self.name,None)==other
    def __ne__(self, other): return lambda obj: getattr(obj,self.name,None)!=other
    def like(self, pattern):
        prefix=pattern[:-1] if pattern.endswith('%') else pattern
        return lambda obj: str(getattr(obj,self.name,None) or '').startswith(prefix)
    def in_(self, values): return lambda obj: getattr(obj,self.name,None) in values
class Col:
    def __init__(self): self.name=None
    def __set_name__(self, owner, name): self.name=name
    def __get__(self,obj,owner): return getattr(obj,'__dict__',{}).get(self.name) if obj is not None else Expr(self.name)
    def __set__(self,obj,val): obj.__dict__[self.name]=val
class Model:
    def __init__(self, **kw):
        for k,v in kw.items(): setattr(self,k,v)
class Inventory(Model):
    id=Col(); business_id=Col(); store_nbr=Col(); family=Col(); current_stock=Col(); unit_cost=Col(); selling_price=Col(); lead_time_days=Col(); pack_size=Col(); minimum_order_quantity=Col(); supplier_name=Col(); updated_at=Col()
class Upload(Model):
    id=Col(); business_id=Col(); dataset_id=Col(); file_name=Col(); original_path=Col(); mapped_path=Col(); status=Col(); rows_accepted=Col(); file_role=Col(); user_id=Col(); country_code=Col(); city=Col(); detected_columns=Col()
class StockMovement(Model):
    id=Col(); business_id=Col(); inventory_id=Col(); movement_type=Col(); quantity=Col(); note=Col(); created_at=Col()
class Supplier(Model):
    id=Col(); business_id=Col(); name=Col(); contact=Col(); email=Col(); phone=Col(); avg_lead_time_days=Col(); lead_time_std_days=Col(); on_time_rate_pct=Col(); delivery_count=Col()
class SupplierProductLink(Model):
    id=Col(); business_id=Col(); supplier_id=Col(); product_id=Col(); lead_time_days=Col(); minimum_order_quantity=Col(); is_primary=Col()
class Query:
    def __init__(self,db,model): self.db=db; self.model=model; self.filters=[]
    def filter(self,*conditions): self.filters.extend(conditions); return self
    def order_by(self,*args): return self
    def _items(self):
        rows=self.db.rows.setdefault(self.model,[])
        return [r for r in rows if all((c(r) if callable(c) else True) for c in self.filters)]
    def all(self): return self._items()
    def first(self):
        items=self._items(); return items[0] if items else None
    def count(self): return len(self._items())
class DB:
    def __init__(self): self.rows={}
    def query(self,model): return Query(self,model)
    def add(self,obj): self.rows.setdefault(type(obj),[]).append(obj)
    def flush(self): pass
    def commit(self): pass
    def rollback(self): pass



def test_approved_dataset_integrates_inventory_supplier_and_movements():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        frames={
          'orders.csv':pd.DataFrame({'order_id':['O1','O2'],'order_date':['2026-10-01','2026-10-02'],'customer_id':['C1','C2'],'location_id':['LOC-1','LOC-1']}),
          'order_items.csv':pd.DataFrame({'order_item_id':['I1','I2','I3'],'order_id':['O1','O1','O2'],'product_id':['P1','P2','P1'],'quantity':[2,1,3],'unit_price':[100,200,100],'unit_cost_at_sale':[60,120,60],'line_total':[200,200,300],'location_id':['LOC-1','LOC-1','LOC-1']}),
          'products.csv':pd.DataFrame({'product_id':['P1','P2'],'product_name':['Flour','Butter'],'category':['Grocery','Dairy'],'unit_cost':[60,120],'standard_selling_price':[100,200],'pack_size':[1,1]}),
          'inventory.csv':pd.DataFrame({'inventory_id':['INV1','INV2'],'product_id':['P1','P2'],'location_id':['LOC-1','LOC-1'],'current_stock':[50,20],'unit_cost':[60,120],'selling_price':[100,200]}),
          'customers.csv':pd.DataFrame({'customer_id':['C1','C2'],'customer_name':['A','B']}),
          'suppliers.csv':pd.DataFrame({'supplier_id':['S1','S2'],'supplier_name':['Supplier One','Supplier Two'],'email':['one@example.in','two@example.in'],'phone':['1234567890','1234567891']}),
          'product_suppliers.csv':pd.DataFrame({'product_supplier_id':['PS1','PS2','PS3'],'product_id':['P1','P2','P1'],'supplier_id':['S1','S2','S1'],'is_primary_supplier':[True,True,False],'supplier_unit_cost':[55,110,45],'minimum_order_quantity':[10,5,99],'lead_time_days':[4,6,99],'effective_from':['2025-01-01','2025-01-01','2026-09-01'],'effective_to':['','','2026-10-01'],'active_status':['Active','Active','Inactive']}),
          'pricing_history.csv':pd.DataFrame({'price_record_id':['PR1','PR2'],'product_id':['P1','P2'],'location_id':['LOC-1','LOC-1'],'effective_date':['2026-09-01','2026-09-01'],'selling_price':[95,190],'unit_cost':[55,110]}),
          'purchase_orders.csv':pd.DataFrame({'purchase_order_id':['PO1','PO2'],'order_date':['2026-09-01','2026-09-02'],'supplier_id':['S1','S2'],'location_id':['LOC-1','LOC-1'],'expected_delivery_date':['2026-09-05','2026-09-06'],'status':['Received','Received']}),
          'receipts.csv':pd.DataFrame({'receipt_id':['R1','R2'],'purchase_order_id':['PO1','PO2'],'purchase_order_item_id':['POI1','POI2'],'supplier_id':['S1','S2'],'product_id':['P1','P2'],'location_id':['LOC-1','LOC-1'],'receipt_date':['2026-09-05','2026-09-08'],'received_quantity':[10,5],'accepted_quantity':[10,5],'rejected_quantity':[0,0],'expected_delivery_date':['2026-09-05','2026-09-06'],'delivery_status':['On Time','Late'],'unit_cost':[55,110]}),
          'stock_movements.csv':pd.DataFrame({'movement_id':['M1','M2'],'movement_date':['2026-09-01','2026-09-02'],'product_id':['P1','P2'],'location_id':['LOC-1','LOC-1'],'movement_type':['Purchase Receipt','Sale'],'quantity_change':[10,2],'reference_type':['RECEIPT','ORDER'],'reference_id':['R1','O1']}),
        }
        paths=[]
        for name,df in frames.items():
            path=root/name; df.to_csv(path,index=False); paths.append((name,str(path)))

        from api.data_discovery import discover_dataset
        discovered=discover_dataset(paths)
        profiles={p['file_name']:p for p in discovered['files']}
        role_by_file={p['file_name']: (p['role_candidates'][0]['role'] if p['role_candidates'] else 'reference') for p in discovered['files']}
        # Write reviewed sidecars from the highest-confidence full-column candidate.
        uploads=[]
        for name,path in paths:
            profile=profiles[name]
            meanings={}
            for col in profile['columns']:
                candidates=col['candidate_meanings']
                meaning=candidates[0]['field'] if candidates and candidates[0]['confidence']>=0.70 else 'unknown_retained'
                meanings[col['column_id']]={'column_name':col['column_name'],'meaning':meaning}
            uid='U'+str(len(uploads)+1)
            (root/f'{uid}_map.json').write_text(json.dumps({'file_name':name,'column_meanings':meanings,'mapping':{},'date_format':'auto'}))
            uploads.append(Upload(id=uid,business_id='B1',dataset_id='D1',file_name=name,original_path=path,mapped_path=None,status='reviewed',rows_accepted=0,file_role=role_by_file[name],user_id='U0',country_code='IN',city=''))
        # Map the profile-generated column names to the sidecar glob expected by code.
        for u in uploads:
            old=root/f'{u.id}_map.json'; new=root/f'{u.id}_x_mapping.json'; old.rename(new)
        review={'business_id':'B1','dataset_id':'D1','relationships':[{'decision':'approve','candidate':c} for c in discovered['relationships']]}
        (root/'D1_relationship_review.json').write_text(json.dumps(review))

        # Replace runtime modules only for this isolated test.
        previous_saas = sys.modules.get('api.saas')
        previous_intelligence = sys.modules.get('api.intelligence')
        saas=types.ModuleType('api.saas'); saas.Inventory=Inventory; saas.Upload=Upload; saas.StockMovement=StockMovement; saas.UPLOAD_DIR=str(root/'out'); Path(saas.UPLOAD_DIR).mkdir();
        def sync_inventory_snapshot(db,user,mapped,source_name='upload'):
            synced=0
            for _,r in mapped.iterrows():
                existing=db.query(Inventory).filter(Inventory.business_id==user.business_id,Inventory.store_nbr==int(r['store_nbr']),Inventory.family==str(r['family'])).first()
                if existing is None:
                    existing=Inventory(id=str(uuid.uuid4()),business_id=user.business_id,store_nbr=int(r['store_nbr']),family=str(r['family']),current_stock=float(r['current_stock']))
                    db.add(existing)
                else: existing.current_stock=float(r['current_stock'])
                for f,t in [('unit_cost','unit_cost'),('current_price','selling_price'),('lead_time_days','lead_time_days'),('pack_size','pack_size'),('minimum_order_quantity','minimum_order_quantity'),('supplier_name','supplier_name')]:
                    if f in r and pd.notna(r[f]): setattr(existing,t,r[f])
                synced+=1
            return {'synced':synced,'movements_recorded':0}
        saas.sync_inventory_snapshot=sync_inventory_snapshot
        sys.modules['api.saas']=saas
        intel=types.ModuleType('api.intelligence'); intel.Supplier=Supplier; intel.SupplierProductLink=SupplierProductLink; sys.modules['api.intelligence']=intel

        # Relationship integration's module was imported before stubbing; its imports are lazy.
        from api.relationship_integration import integrate_approved_dataset
        db=DB(); user=types.SimpleNamespace(id='USER1',business_id='B1'); batch=types.SimpleNamespace(id='D1',status='mapped',country_code='IN',city='')
        result=integrate_approved_dataset(db,user,batch,uploads)
        assert result['status']=='processed', result
        assert result['rows_after_aggregation'] > 0
        assert len(db.rows.get(Inventory,[]))==2, db.rows.get(Inventory,[])
        assert all(x.family in {'Flour','Butter'} for x in db.rows[Inventory])
        assert db.rows[Inventory][0].lead_time_days in {4,6}
        assert db.rows[Inventory][0].minimum_order_quantity in {5,10}
        assert result['supplier_sync']['product_links_saved'] == 2
        assert db.rows[Inventory][0].selling_price in {100,200}
        assert result['supplier_sync']['delivery_performance']['deliveries_evaluated'] >= 1, result['supplier_sync']
        assert any(s.avg_lead_time_days is not None for s in db.rows[Supplier])
        assert any(s.on_time_rate_pct is not None for s in db.rows[Supplier])
        assert result['stock_movement_sync']['events_imported'] >= 1, result['stock_movement_sync']
        assert len(db.rows.get(StockMovement, [])) >= 1
    if previous_saas is None:
        sys.modules.pop('api.saas', None)
    else:
        sys.modules['api.saas'] = previous_saas
    if previous_intelligence is None:
        sys.modules.pop('api.intelligence', None)
    else:
        sys.modules['api.intelligence'] = previous_intelligence
