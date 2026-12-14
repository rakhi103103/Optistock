import { useId } from 'react';
import Icon from './Icon.jsx';
import { LoadingState, ErrorState, EmptyState, ErrorBanner } from './States.jsx';
import { formatNumber } from '../utils/format.js';
import { SEARCH_MAX_LENGTH } from '../config.js';

/**
 * Server-side data table: sortable columns, search, paging (25 rows), sticky header.
 * `list` is the result of useList(). Columns: { key, label, align, numeric, sortable, render }.
 */
export default function DataTable({
  list,
  columns,
  rowKey,
  onRowClick,
  rowLabel,
  caption,
  searchPlaceholder = 'Search',
  toolbar,
  emptyTitle = 'No matching records',
  emptyText = 'Try a different search or clear the filters.',
  searchable = true,
}) {
  const searchId = useId();
  const { data, loading, slow, error, reload, page, page_size, sort, setSort, search, setSearch, setPage } = list;
  const items = Array.isArray(data?.items) ? data.items : [];
  const total = Number(data?.total_items) || 0;
  const pages = Math.max(1, Math.ceil(total / (data?.page_size || page_size)));
  const from = total === 0 ? 0 : (page - 1) * page_size + 1;
  const to = Math.min(total, page * page_size);

  return (
    <div className="card table-card">
      {(searchable || toolbar) && (
        <div className="table-toolbar">
          {searchable && (
            <div className="search">
              <label htmlFor={searchId} className="sr-only">
                {searchPlaceholder}
              </label>
              <input
                id={searchId}
                type="search"
                className="input"
                placeholder={searchPlaceholder}
                value={search}
                maxLength={SEARCH_MAX_LENGTH}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          )}
          {toolbar}
        </div>
      )}

      {!data && loading && <LoadingState slow={slow} />}
      {!data && !loading && error && <ErrorState error={error} onRetry={reload} />}
      {data && <ErrorBanner error={error} onRetry={reload} />}
      {data?.availability?.reason && (data.availability.available === false ? null : (
        <div className="banner banner-info" role="note">
          <Icon name="info" />
          <span>{data.availability.reason}</span>
        </div>
      ))}
      {data && items.length === 0 && (
        data?.availability?.available === false && data.availability.reason
          ? <EmptyState icon="info" title="Not available yet" text={data.availability.reason} />
          : <EmptyState title={emptyTitle} text={emptyText} />
      )}

      {data && items.length > 0 && (
        <>
          <div className={`table-wrap ${loading ? 'is-updating' : ''}`} aria-busy={loading || undefined}>
            <table className="table">
              {caption && <caption className="sr-only">{caption}</caption>}
              <thead>
                <tr>
                  {columns.map((col) => {
                    const sorted = sort.sort_by === col.key;
                    const ariaSort = sorted ? (sort.sort_dir === 'asc' ? 'ascending' : 'descending') : 'none';
                    return (
                      <th
                        key={col.key}
                        scope="col"
                        className={`${col.numeric || col.align === 'right' ? 'num' : ''} ${col.className || ''}`}
                        aria-sort={col.sortable === false ? undefined : ariaSort}
                      >
                        {col.sortable === false ? (
                          col.label
                        ) : (
                          <button type="button" className="th-sort" onClick={() => setSort(col.key, col.numeric)}>
                            {col.label}
                            <span className={`sort-ind ${sorted ? 'active' : ''}`} aria-hidden="true">
                              {sorted ? (sort.sort_dir === 'asc' ? '▲' : '▼') : '↕'}
                            </span>
                          </button>
                        )}
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {items.map((row, i) => {
                  const clickable = !!onRowClick;
                  return (
                    <tr
                      key={rowKey ? rowKey(row) : i}
                      className={clickable ? 'clickable' : ''}
                      tabIndex={clickable ? 0 : undefined}
                      aria-label={clickable && rowLabel ? rowLabel(row) : undefined}
                      onClick={clickable ? () => onRowClick(row) : undefined}
                      onKeyDown={
                        clickable
                          ? (e) => {
                              if (e.target !== e.currentTarget) return;
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                onRowClick(row);
                              }
                            }
                          : undefined
                      }
                    >
                      {columns.map((col) => (
                        <td key={col.key} className={`${col.numeric || col.align === 'right' ? 'num' : ''} ${col.className || ''}`}>
                          {col.render ? col.render(row) : row[col.key] ?? '—'}
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="pager">
            <span className="muted small" aria-live="polite">
              Showing {formatNumber(from)}–{formatNumber(to)} of {formatNumber(total)}
            </span>
            <div className="pager-buttons">
              <button type="button" className="btn btn-small btn-secondary" disabled={page <= 1 || loading} onClick={() => setPage(page - 1)}>
                <Icon name="left" /> <span>Previous</span>
              </button>
              <span className="small">
                Page {page} of {pages}
              </span>
              <button type="button" className="btn btn-small btn-secondary" disabled={page >= pages || loading} onClick={() => setPage(page + 1)}>
                <span>Next</span> <Icon name="right" />
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
