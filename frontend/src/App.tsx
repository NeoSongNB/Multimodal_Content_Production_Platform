import { lazy, Suspense, useState } from 'react';
import { Link, Navigate, NavLink, Route, Routes, useLocation, useParams } from 'react-router-dom';
import PageTransition from './components/PageTransition';
import SessionGate from './components/SessionGate';
import StudioIcon from './components/StudioIcon';
import AssetPage from './pages/AssetPage';
import ContentListPage from './pages/ContentListPage';
import ContentNewPage from './pages/ContentNewPage';
import TaskDetailPage from './pages/TaskDetailPage';
import TaskListPage from './pages/TaskListPage';
import UploadPage from './pages/UploadPage';
import { isLocalSession, setSessionToken } from './services/session';

const ContentDetailPage = lazy(() => import('./pages/ContentDetailPage'));

function TaskDetailRoute() {
  const { taskId } = useParams();
  return <TaskDetailPage key={taskId} />;
}

function ContentDetailRoute() {
  const { workflowId } = useParams();
  return (
    <Suspense fallback={<section className="surface empty-state" role="status">正在加载工作流…</section>}>
      <ContentDetailPage key={workflowId} />
    </Suspense>
  );
}

function Workbench() {
  const { pathname } = useLocation();
  const [compact, setCompact] = useState(() => sessionStorage.getItem('studio-nav-compact') === 'true');
  const isVideo = pathname === '/upload' || pathname.startsWith('/tasks');
  return (
      <div className="studio" data-compact={compact}>
        <a className="btn-primary skip-to-content" href="#main-content">跳到主要内容</a>
        <aside className="studio-sidebar">
          <NavLink className="studio-brand" to="/tasks">
            <span className="brand-mark"><StudioIcon name="studio" /></span>
            <span>内容工坊<small>项目 A</small></span>
          </NavLink>
          <nav id="studio-navigation" aria-label="工作台">
            <Link aria-label="视频裁切" title={compact ? '视频裁切' : undefined} className={isVideo ? 'active' : ''} to="/tasks" aria-current={isVideo ? 'page' : undefined}>
              <StudioIcon name="video" /><span className="nav-label">视频裁切</span>
            </Link>
            <NavLink to="/content" aria-label="图文生产" title={compact ? '图文生产' : undefined}><StudioIcon name="article" /><span className="nav-label">图文生产</span></NavLink>
            <NavLink to="/assets" aria-label="素材中心" title={compact ? '素材中心' : undefined}><StudioIcon name="assets" /><span className="nav-label">素材中心</span></NavLink>
          </nav>
        </aside>
        <div className="studio-main">
          <header className="studio-topbar">
            <div>
              <button type="button" className="btn-quiet nav-toggle" aria-controls="studio-navigation"
                aria-expanded={!compact} aria-label={compact ? '展开侧边栏' : '收起侧边栏'} onClick={() => {
                  sessionStorage.setItem('studio-nav-compact', String(!compact));
                  setCompact(!compact);
                }}><StudioIcon name="studio" /></button>
              <span>多模态内容工作台</span>
            </div>
            <div>
              {isLocalSession() && <span className="studio-account">本地预览账号</span>}
              <button className="btn-quiet" onClick={() => setSessionToken(null)}>退出</button>
            </div>
          </header>
          <main className="studio-page" id="main-content" tabIndex={-1}>
            <PageTransition><Routes>
              <Route path="/" element={<Navigate to="/tasks" replace />} />
              <Route path="/upload" element={<UploadPage />} />
              <Route path="/tasks" element={<TaskListPage />} />
              <Route path="/tasks/:taskId" element={<TaskDetailRoute />} />
              <Route path="/assets/:assetId?" element={<AssetPage />} />
              <Route path="/content" element={<ContentListPage />} />
              <Route path="/content/new" element={<ContentNewPage />} />
              <Route path="/content/:workflowId" element={<ContentDetailRoute />} />
              <Route path="*" element={<Navigate to="/tasks" replace />} />
            </Routes></PageTransition>
          </main>
        </div>
      </div>
  );
}

export default function App() {
  return <SessionGate><Workbench /></SessionGate>;
}
