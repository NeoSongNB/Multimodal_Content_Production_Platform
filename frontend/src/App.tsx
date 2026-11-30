import { Navigate, NavLink, Route, Routes, useLocation, useParams } from 'react-router-dom';
import SessionGate from './components/SessionGate';
import StudioIcon from './components/StudioIcon';
import AssetPage from './pages/AssetPage';
import ContentDetailPage from './pages/ContentDetailPage';
import ContentListPage from './pages/ContentListPage';
import ContentNewPage from './pages/ContentNewPage';
import TaskDetailPage from './pages/TaskDetailPage';
import TaskListPage from './pages/TaskListPage';
import UploadPage from './pages/UploadPage';
import { isLocalSession, setSessionToken } from './services/session';

function TaskDetailRoute() {
  const { taskId } = useParams();
  return <TaskDetailPage key={taskId} />;
}

function ContentDetailRoute() {
  const { workflowId } = useParams();
  return <ContentDetailPage key={workflowId} />;
}

function Workbench() {
  const { pathname } = useLocation();
  const isVideo = pathname === '/upload' || pathname.startsWith('/tasks');
  return (
      <div className="studio">
        <aside className="studio-sidebar">
          <NavLink className="studio-brand" to="/tasks">
            <span className="brand-mark"><StudioIcon name="studio" /></span>
            <span>内容工坊<small>项目 A</small></span>
          </NavLink>
          <nav aria-label="工作台">
            <NavLink className={isVideo ? 'active' : ''} to="/tasks" aria-current={isVideo ? 'page' : undefined}>
              <StudioIcon name="video" />视频裁切
            </NavLink>
            <NavLink to="/content"><StudioIcon name="article" />图文生产</NavLink>
            <NavLink to="/assets"><StudioIcon name="assets" />素材中心</NavLink>
          </nav>
        </aside>
        <div className="studio-main">
          <header className="studio-topbar">
            <span>多模态内容工作台</span>
            <div>
              {isLocalSession() && <span className="studio-account">本地预览账号</span>}
              <button className="btn-quiet" onClick={() => setSessionToken(null)}>退出</button>
            </div>
          </header>
          <main className="studio-page" id="main-content">
            <Routes>
              <Route path="/" element={<Navigate to="/tasks" replace />} />
              <Route path="/upload" element={<UploadPage />} />
              <Route path="/tasks" element={<TaskListPage />} />
              <Route path="/tasks/:taskId" element={<TaskDetailRoute />} />
              <Route path="/assets/:assetId?" element={<AssetPage />} />
              <Route path="/content" element={<ContentListPage />} />
              <Route path="/content/new" element={<ContentNewPage />} />
              <Route path="/content/:workflowId" element={<ContentDetailRoute />} />
              <Route path="*" element={<Navigate to="/tasks" replace />} />
            </Routes>
          </main>
        </div>
      </div>
  );
}

export default function App() {
  return <SessionGate><Workbench /></SessionGate>;
}
