import { EmptyState } from '../components/States.jsx';
import { Link } from 'react-router-dom';

export default function NotFoundPage() {
  return (
    <EmptyState
      icon="help"
      title="Page not found"
      text="The page you asked for does not exist."
      action={
        <Link className="btn btn-secondary" to="/">
          Back to dashboard
        </Link>
      }
    />
  );
}
