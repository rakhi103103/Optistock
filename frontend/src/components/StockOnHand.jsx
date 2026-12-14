import { useMemo, useState } from 'react';
import * as api from '../api/endpoints.js';
import { useApi } from '../hooks/useApi.js';
import { useAppData } from '../context/AppDataContext.jsx';
import { useAuth } from '../auth/AuthContext.jsx';
import { useToast } from '../context/ToastContext.jsx';
import { can } from '../utils/roles.js';
import { errorMessage } from '../api/client.js';
import { formatDateTime, formatMoney, formatUnits } from '../utils/format.js';
import { LoadingState, ErrorState, EmptyState } from './States.jsx';

const PAGE = 25;

/** Current stock per store/product, with manual adjustments and new items. */
export default function StockOnHand({ storeFilter = '', familyFilter = '' }) {
  const { user } = useAuth();
  const toast = useToast();
  const { stores, families, storeLabel, currency_symbol } = useAppData();
  const canEdit = can(user, 'upload');
  const result = useApi(() => api.getBusinessInventory(), []);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState(null);
  const [move, setMove] = useState({ movement_type: 'stock_in', quantity: '', note: '' });
  const [adding, setAdding] = useState(false);
  const [newItem, setNewItem] = useState({ store_nbr: '', family: '', current_stock: '', unit_cost: '', selling_price: '', lead_time_days: '' });
  const [busy, setBusy] = useState(false);

  const rows = useMemo(() => {
    const items = Array.isArray(result.data) ? result.data : [];
    const q = search.trim().toLowerCase();
    return items
      .filter((r) => storeFilter === '' || String(r.store_nbr) === String(storeFilter))
      .filter((r) => !familyFilter || r.family === familyFilter)
      .filter((r) => !q || r.family.toLowerCase().includes(q) || storeLabel(r.store_nbr).toLowerCase().includes(q))
      .sort((a, b) => storeLabel(a.store_nbr).localeCompare(storeLabel(b.store_nbr)) || a.family.localeCompare(b.family));
  }, [result.data, search, storeFilter, familyFilter, storeLabel]);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const visible = rows.slice((page - 1) * PAGE, page * PAGE);

  const saveMovement = async (row) => {
    const quantity = Number(move.quantity);
    if (!(quantity > 0)) { toast.error('Enter a quantity greater than zero.'); return; }
    setBusy(true);
    try {
      await api.addStockMovement({ inventory_id: row.id, movement_type: move.movement_type, quantity, note: move.note || 'Manual update' });
      toast.success('Stock updated. Risk and reorder figures use the new quantity.');
      setEditing(null);
      setMove({ movement_type: 'stock_in', quantity: '', note: '' });
      result.reload();
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  const saveItem = async (event) => {
    event.preventDefault();
    if (newItem.store_nbr === '' || !newItem.family || newItem.current_stock === '') {
      toast.error('Choose a store and product and enter the current stock.');
      return;
    }
    const number = (v) => (v === '' ? null : Number(v));
    setBusy(true);
    try {
      await api.saveInventory({
        store_nbr: Number(newItem.store_nbr), family: newItem.family, current_stock: Number(newItem.current_stock),
        unit_cost: number(newItem.unit_cost), selling_price: number(newItem.selling_price), lead_time_days: number(newItem.lead_time_days),
      });
      toast.success('Stock item saved.');
      setAdding(false);
      setNewItem({ store_nbr: '', family: '', current_stock: '', unit_cost: '', selling_price: '', lead_time_days: '' });
      result.reload();
    } catch (error) {
      toast.error(errorMessage(error));
    } finally {
      setBusy(false);
    }
  };

  if (!result.data && result.loading) return <LoadingState label="Loading stock..." />;
  if (!result.data && result.error) return <ErrorState error={result.error} onRetry={result.reload} />;

  return (
    <div className="card table-card">
      <div className="table-toolbar">
        <div className="search">
          <label htmlFor="stock-search" className="sr-only">Search stock</label>
          <input id="stock-search" type="search" className="input" placeholder="Search products or stores" value={search} maxLength={100}
            onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
        </div>
        {canEdit && (
          <button type="button" className="btn btn-secondary btn-small" onClick={() => setAdding((v) => !v)}>
            {adding ? 'Close' : 'Add or update an item'}
          </button>
        )}
      </div>

      {adding && (
        <form className="stock-add-form row wrap gap-12" onSubmit={saveItem} style={{ padding: '12px 16px', alignItems: 'flex-end' }}>
          <div className="filter">
            <label htmlFor="add-store">Store</label>
            <select id="add-store" className="input" value={newItem.store_nbr} onChange={(e) => setNewItem((v) => ({ ...v, store_nbr: e.target.value }))}>
              <option value="">Choose…</option>
              {stores.map((s) => <option key={s.store_nbr} value={s.store_nbr}>{s.label || `Store ${s.store_nbr}`}</option>)}
            </select>
          </div>
          <div className="filter">
            <label htmlFor="add-product">Product</label>
            <select id="add-product" className="input" value={newItem.family} onChange={(e) => setNewItem((v) => ({ ...v, family: e.target.value }))}>
              <option value="">Choose…</option>
              {families.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
          </div>
          {[['current_stock', 'Current stock'], ['unit_cost', 'Unit cost'], ['selling_price', 'Selling price'], ['lead_time_days', 'Lead time (days)']].map(([key, label]) => (
            <div className="filter" key={key}>
              <label htmlFor={`add-${key}`}>{label}</label>
              <input id={`add-${key}`} type="number" min="0" step="any" className="input" value={newItem[key]}
                onChange={(e) => setNewItem((v) => ({ ...v, [key]: e.target.value }))} />
            </div>
          ))}
          <button type="submit" className="btn btn-primary btn-small" disabled={busy}>Save item</button>
        </form>
      )}

      {rows.length === 0 ? (
        <EmptyState title="No stock records" text="Upload a current-stock file on the Upload page, or add items here." />
      ) : (
        <>
          <div className="table-wrap">
            <table className="table">
              <caption className="sr-only">Stock on hand by store and product</caption>
              <thead>
                <tr>
                  <th scope="col">Store</th>
                  <th scope="col">Product</th>
                  <th scope="col" className="num">On hand</th>
                  <th scope="col" className="num">Unit cost</th>
                  <th scope="col" className="num">Selling price</th>
                  <th scope="col" className="num">Lead time</th>
                  <th scope="col">Supplier</th>
                  <th scope="col">Updated</th>
                  {canEdit && <th scope="col">Adjust</th>}
                </tr>
              </thead>
              <tbody>
                {visible.map((r) => (
                  <tr key={r.id}>
                    <td>{storeLabel(r.store_nbr)}</td>
                    <td>{r.family}</td>
                    <td className="num"><strong>{formatUnits(r.current_stock)}</strong></td>
                    <td className="num">{formatMoney(r.unit_cost, currency_symbol)}</td>
                    <td className="num">{formatMoney(r.selling_price, currency_symbol)}</td>
                    <td className="num">{r.lead_time_days ? `${r.lead_time_days} d` : '—'}</td>
                    <td>{r.supplier_name || '—'}</td>
                    <td className="small muted">{formatDateTime(r.updated_at)}</td>
                    {canEdit && (
                      <td>
                        {editing === r.id ? (
                          <span className="row gap-8 wrap">
                            <select className="input input-small" aria-label="Movement type" value={move.movement_type}
                              onChange={(e) => setMove((m) => ({ ...m, movement_type: e.target.value }))}>
                              <option value="stock_in">Received (+)</option>
                              <option value="stock_out">Sold / removed (−)</option>
                              <option value="adjustment">Set count to</option>
                            </select>
                            <input className="input input-small" type="number" min="0" step="any" aria-label="Quantity" style={{ width: 90 }}
                              value={move.quantity} onChange={(e) => setMove((m) => ({ ...m, quantity: e.target.value }))} />
                            <button type="button" className="btn btn-primary btn-small" disabled={busy} onClick={() => saveMovement(r)}>Save</button>
                            <button type="button" className="btn btn-ghost btn-small" onClick={() => setEditing(null)}>Cancel</button>
                          </span>
                        ) : (
                          <button type="button" className="btn btn-secondary btn-small" onClick={() => setEditing(r.id)}>Adjust</button>
                        )}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="table-footer row space-between wrap gap-8" style={{ padding: '12px 16px' }}>
            <span className="small muted">Showing {(page - 1) * PAGE + 1}–{Math.min(rows.length, page * PAGE)} of {rows.length}</span>
            <span className="row gap-8">
              <button type="button" className="btn btn-small btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
              <span className="small">Page {page} of {pages}</span>
              <button type="button" className="btn btn-small btn-secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</button>
            </span>
          </div>
        </>
      )}
    </div>
  );
}
