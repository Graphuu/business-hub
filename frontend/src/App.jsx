import { Lock } from 'lucide-react'
import { Route, Routes } from 'react-router-dom'
import { useAuth } from './components/Auth'
import EmptyState from './components/EmptyState'
import Layout from './components/Layout'
import AdHocQuery from './pages/AdHocQuery'
import AIBuilder from './pages/AIBuilder'
import DashboardViewer from './pages/DashboardViewer'
import Dashboards from './pages/Dashboards'
import DataSources from './pages/DataSources'
import Datasets from './pages/Datasets'
import Governance from './pages/Governance'
import Overview from './pages/Overview'
import PipelineBuilder from './pages/PipelineBuilder'
import Pipelines from './pages/Pipelines'
import TransformBuilder from './pages/TransformBuilder'
import Transforms from './pages/Transforms'

function Need({ permission, children }) {
  return useAuth().can(permission) ? children : <EmptyState icon={Lock} title="Your role doesn't include this page. Ask an admin for access." />
}

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Overview />} />
        <Route path="/ai" element={<Need permission="ai.use"><AIBuilder /></Need>} />
        <Route path="/sources" element={<Need permission="sources.manage"><DataSources /></Need>} />
        <Route path="/pipelines" element={<Need permission="pipelines.manage"><Pipelines /></Need>} />
        <Route path="/pipelines/new" element={<Need permission="pipelines.manage"><PipelineBuilder /></Need>} />
        <Route path="/pipelines/:id" element={<Need permission="pipelines.manage"><PipelineBuilder /></Need>} />
        <Route path="/transforms" element={<Need permission="transforms.manage"><Transforms /></Need>} />
        <Route path="/transforms/new" element={<Need permission="transforms.manage"><TransformBuilder /></Need>} />
        <Route path="/transforms/:id" element={<Need permission="transforms.manage"><TransformBuilder /></Need>} />
        <Route path="/datasets" element={<Datasets />} />
        <Route path="/query" element={<Need permission="query.run"><AdHocQuery /></Need>} />
        <Route path="/dashboards" element={<Dashboards />} />
        <Route path="/dashboards/:id" element={<DashboardViewer />} />
        <Route path="/governance" element={<Need permission="admin"><Governance /></Need>} />
      </Routes>
    </Layout>
  )
}
