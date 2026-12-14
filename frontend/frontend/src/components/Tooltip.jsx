import { useId } from 'react';

/**
 * Tooltip that opens on hover and on keyboard focus. The trigger is focusable and
 * described by the tooltip text, so screen readers read it too.
 */
export default function Tooltip({ content, children, className = '' }) {
  const id = useId();
  if (!content) return children;
  return (
    <span className={`tt ${className}`} tabIndex={0} aria-describedby={id} onClick={(e) => e.stopPropagation()}>
      {children}
      <span role="tooltip" id={id} className="tt-bubble">
        {content}
      </span>
    </span>
  );
}
