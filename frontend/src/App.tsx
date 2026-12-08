import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { AlertTriangle, RefreshCw } from 'lucide-react'
import { AuthProvider, useAuth } from './lib/auth'
import { ThemeProvider } from './lib/theme'
import { Spinner, ToastProvider } from './components/ui'
import Layout from './components/Layout'
import SignIn from './components/SignIn'
import Dashboard from './pages/Dashboard'
import Leads from './pages/Leads'
import Pipeline from './pages/Pipeline'
import Tasks from './pages/Tasks'
import Reports from './pages/Reports'
import Finder from './pages/Finder'
import AIPage from './pages/AI'
import Settings from './pages/Settings'
import Audit from './pages/Audit'
import System from './pages/System'

/** Admin pages: a user who follows a link lands on the dashboard instead. */
function AdminOnly({ children }: { children: React.ReactNode }) {
  const { isAdmin } = useAuth()
  return isAdmin ? <>{children}</> : <Navigate to="/" replace />
}

function Ready({ children }: { children: React.ReactNode }) {
  const { user, loading, needsLogin, error, starting, waited, retry } = useAuth()
  if (loading) {
    return (
      <div className="grid h-full place-items-center text-ink-400">
        <Spinner className="h-6 w-6" />
      </div>
    )
  }
  if (starting) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="card max-w-md p-6 text-center">
          <Spinner className="mx-auto mb-3 h-6 w-6" />
          <p className="font-semibold text-ink-900">Waiting for the API…</p>
          <p className="mt-1.5 text-sm text-ink-500">
            The backend isn't answering yet. This page connects on its own as soon as it's up.
          </p>
          <p className="mt-3 text-xs text-ink-400">Waiting {waited}s</p>
          <button onClick={retry} className="btn-ghost btn-sm mt-3">
            <RefreshCw className="h-3.5 w-3.5" /> Try now
          </button>
        </div>
      </div>
    )
  }
  if (needsLogin) return <SignIn />
  if (!user) {
    return (
      <div className="grid h-full place-items-center p-6">
        <div className="card max-w-md p-6 text-center">
          <AlertTriangle className="mx-auto mb-3 h-6 w-6 text-amber-500" />
          <p className="font-semibold text-ink-900">Could not load your account</p>
          {error && <p className="mt-1.5 break-words text-sm text-ink-500">{error}</p>}
          <button onClick={retry} className="btn-ghost btn-sm mt-4">
            <RefreshCw className="h-3.5 w-3.5" /> Try again
          </button>
        </div>
      </div>
    )
  }
  return <>{children}</>
}

export default function App() {
  return (
    <BrowserRouter>
      <ThemeProvider>
        <AuthProvider>
          <ToastProvider>
            <Routes>
              <Route path="/" element={<Ready><Layout /></Ready>}>
                <Route index element={<Dashboard />} />
                <Route path="leads" element={<Leads />} />
                <Route path="pipeline" element={<Pipeline />} />
                <Route path="tasks" element={<Tasks />} />
                <Route path="reports" element={<Reports />} />
                <Route path="finder" element={<Finder />} />
                <Route path="ai" element={<AdminOnly><AIPage /></AdminOnly>} />
                <Route path="settings" element={<AdminOnly><Settings /></AdminOnly>} />
                <Route path="audit" element={<AdminOnly><Audit /></AdminOnly>} />
                <Route path="system" element={<AdminOnly><System /></AdminOnly>} />
              </Route>
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </ToastProvider>
        </AuthProvider>
      </ThemeProvider>
    </BrowserRouter>
  )
}
