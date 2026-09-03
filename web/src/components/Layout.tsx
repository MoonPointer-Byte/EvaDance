import { Outlet } from 'react-router-dom';

export default function Layout() {
  return (
    <div className="layout layout-single">
      <main className="main">
        <div className="main-inner">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
