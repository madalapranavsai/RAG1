import React, { useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import {
  BookOpen,
  FolderArchive,
  MessageSquare,
  BarChart3,
  CheckCircle,
  LogOut,
  Building,
  Menu,
  X,
  FileCheck,
  ChevronsUpDown,
  Check,
  Plus,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api } from '../api/client';

export const Layout: React.FC = () => {
  const { user, logout, refreshUser } = useAuth();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [wsDropdownOpen, setWsDropdownOpen] = useState(false);
  const [creatingWs, setCreatingWs] = useState(false);
  const [newWsName, setNewWsName] = useState('');
  const [wsBusy, setWsBusy] = useState(false);
  const navigate = useNavigate();

  const handleLogout = async () => {
    await logout();
    navigate('/login');
  };

  const handleSwitchWorkspace = async (workspaceId: string) => {
    if (workspaceId === user?.workspace_id || wsBusy) {
      setWsDropdownOpen(false);
      return;
    }
    setWsBusy(true);
    try {
      await api.workspaces.switch(workspaceId);
      await refreshUser();
      setWsDropdownOpen(false);
      // Reload active route data cleanly under the new tenant workspace
      window.location.reload();
    } catch (err: any) {
      alert(err?.message || 'Failed to switch workspace.');
    } finally {
      setWsBusy(false);
    }
  };

  const handleCreateWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newWsName.trim();
    if (trimmed.length < 2 || wsBusy) return;
    setWsBusy(true);
    try {
      await api.workspaces.create(trimmed);
      setNewWsName('');
      setCreatingWs(false);
      setWsDropdownOpen(false);
      await refreshUser();
      window.location.reload();
    } catch (err: any) {
      alert(err?.message || 'Failed to create workspace.');
    } finally {
      setWsBusy(false);
    }
  };

  const workspaces = user?.workspaces || [];

  const navItems = [
    { to: '/', label: 'Workspace Overview', icon: BookOpen, folio: '01' },
    { to: '/documents', label: 'Archival Vault & Sandbox', icon: FolderArchive, folio: '02' },
    { to: '/chat', label: 'Research Transcript', icon: MessageSquare, folio: '03' },
    { to: '/usage', label: 'Capacity & Token Ledger', icon: BarChart3, folio: '04' },
    { to: '/evals', label: 'Quality Certification', icon: CheckCircle, folio: '05' },
  ];

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#faf9f5] text-[#1c1917]">
      {/* Mobile Menu Backdrop */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-40 bg-stone-900/30 backdrop-blur-sm lg:hidden"
          onClick={() => setMobileMenuOpen(false)}
        />
      )}

      {/* Swiss Editorial Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-50 flex w-68 flex-col border-r border-[#e5e3dc] bg-[#f4f3ee] transition-transform lg:static lg:translate-x-0 ${
          mobileMenuOpen ? 'translate-x-0 shadow-2xl' : '-translate-x-full'
        }`}
      >
        {/* Masthead */}
        <div className="flex h-16 items-center justify-between px-5 border-b border-[#e5e3dc]">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-editorial text-lg font-bold tracking-tight text-[#1c1917]">
                DocuMind
              </span>
              <span className="stamp-badge">ARCHIVE</span>
            </div>
            <p className="font-mono text-[9px] uppercase tracking-wider text-[#78716c] mt-0.5">
              Enterprise Knowledge Base
            </p>
          </div>
          <button
            onClick={() => setMobileMenuOpen(false)}
            className="rounded p-1 text-[#78716c] hover:bg-[#eae8e1] hover:text-[#1c1917] lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Interactive Multi-Workspace Switcher */}
        <div className="p-3 border-b border-[#e5e3dc] relative">
          <button
            type="button"
            onClick={() => setWsDropdownOpen((prev) => !prev)}
            className="w-full flex items-center justify-between rounded-lg bg-[#ffffff] p-2.5 border border-[#e5e3dc] hover:border-[#1c1917] shadow-xs transition-all text-left"
          >
            <div className="flex items-center gap-2 min-w-0">
              <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded bg-[#f5f4ef] text-[#44403c] border border-[#e5e3dc]">
                <Building className="h-3.5 w-3.5" />
              </div>
              <div className="min-w-0">
                <p className="text-xs font-semibold text-[#1c1917] truncate leading-tight">
                  {user?.workspace_name || 'Workspace'}
                </p>
                <p className="font-mono text-[9px] text-[#78716c] uppercase tracking-wider">
                  {user?.role || 'member'}
                </p>
              </div>
            </div>
            <ChevronsUpDown className="h-3.5 w-3.5 text-[#78716c] shrink-0" />
          </button>

          {wsDropdownOpen && (
            <div className="mt-1.5 rounded-lg border border-[#d6d3cd] bg-white p-1.5 shadow-lg space-y-1">
              <div className="px-2 py-1 font-mono text-[9px] uppercase tracking-wider text-[#78716c]">
                Tenant Workspaces ({workspaces.length || 1})
              </div>

              <div className="max-h-40 overflow-y-auto space-y-0.5">
                {workspaces.map((ws) => {
                  const isActive = ws.id === user?.workspace_id;
                  return (
                    <button
                      key={ws.id}
                      type="button"
                      disabled={wsBusy}
                      onClick={() => handleSwitchWorkspace(ws.id)}
                      className={`w-full flex items-center justify-between rounded px-2 py-1.5 text-xs transition-colors ${
                        isActive
                          ? 'bg-[#f4f3ee] text-[#1c1917] font-semibold'
                          : 'text-[#57534e] hover:bg-[#faf9f5] hover:text-[#1c1917]'
                      }`}
                    >
                      <span className="truncate">{ws.name}</span>
                      {isActive && <Check className="w-3.5 h-3.5 text-[#1c1917] shrink-0" />}
                    </button>
                  );
                })}
              </div>

              <div className="border-t border-[#e5e3dc] pt-1">
                {creatingWs ? (
                  <form onSubmit={handleCreateWorkspace} className="space-y-1.5 p-1">
                    <input
                      type="text"
                      value={newWsName}
                      onChange={(e) => setNewWsName(e.target.value)}
                      placeholder="Workspace name..."
                      autoFocus
                      minLength={2}
                      maxLength={80}
                      className="w-full rounded border border-[#d6d3cd] bg-[#faf9f5] px-2 py-1 text-xs text-[#1c1917] focus:border-[#1c1917] focus:bg-white focus:outline-none"
                    />
                    <div className="flex items-center justify-end gap-1">
                      <button
                        type="button"
                        onClick={() => {
                          setCreatingWs(false);
                          setNewWsName('');
                        }}
                        className="px-2 py-0.5 text-[10px] text-[#78716c] hover:text-[#1c1917]"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={wsBusy || newWsName.trim().length < 2}
                        className="rounded bg-[#1c1917] px-2.5 py-0.5 text-[10px] font-semibold text-white hover:bg-[#292524] disabled:opacity-40"
                      >
                        Create
                      </button>
                    </div>
                  </form>
                ) : (
                  <button
                    type="button"
                    onClick={() => setCreatingWs(true)}
                    className="w-full flex items-center gap-1.5 rounded px-2 py-1.5 text-xs font-medium text-[#44403c] hover:bg-[#faf9f5] hover:text-[#1c1917]"
                  >
                    <Plus className="w-3.5 h-3.5" />
                    <span>New Workspace</span>
                  </button>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Navigation Links */}
        <nav className="flex-1 space-y-1 p-3 overflow-y-auto">
          <div className="px-2 py-1 text-[9px] font-mono uppercase tracking-widest text-[#78716c]">
            INDEX SECTIONS
          </div>
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === '/'}
                onClick={() => setMobileMenuOpen(false)}
                className={({ isActive }) =>
                  `group flex items-center justify-between rounded-lg px-2.5 py-2 text-xs transition-all interactive-press ${
                    isActive
                      ? 'bg-[#ffffff] text-[#1c1917] font-semibold border border-[#d6d3cd] shadow-xs'
                      : 'text-[#57534e] hover:bg-[#eae8e1] hover:text-[#1c1917]'
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    <div className="flex items-center gap-2.5">
                      <Icon
                        className={`h-4 w-4 shrink-0 ${
                          isActive ? 'text-[#1c1917]' : 'text-[#78716c] group-hover:text-[#1c1917]'
                        }`}
                      />
                      <span>{item.label}</span>
                    </div>
                    <span className="font-mono text-[9px] text-[#a8a29e]">{item.folio}</span>
                  </>
                )}
              </NavLink>
            );
          })}

          <div className="pt-4 mt-4 border-t border-[#e5e3dc]">
            <div className="p-3 rounded-lg bg-[#ffffff] border border-[#e5e3dc] shadow-xs">
              <div className="flex items-center gap-1.5 text-[#1c1917] text-xs font-semibold mb-1">
                <FileCheck className="w-3.5 h-3.5 text-[#b45309]" />
                <span className="font-editorial text-xs font-bold">Grounded Specification</span>
              </div>
              <p className="text-[10px] text-[#78716c] leading-relaxed">
                Corrective RAG engine verifying claims against primary archival sources.
              </p>
            </div>
          </div>
        </nav>

        {/* User Account / Sign Out */}
        <div className="p-3 border-t border-[#e5e3dc]">
          <div className="flex items-center justify-between rounded-lg bg-[#ffffff] p-2 border border-[#e5e3dc] shadow-xs">
            <div className="min-w-0 pr-2">
              <p className="text-xs font-semibold text-[#1c1917] truncate">{user?.email}</p>
              <p className="font-mono text-[9px] text-[#78716c]">Verified Tenant</p>
            </div>
            <button
              onClick={handleLogout}
              title="Sign Out"
              className="flex h-7 w-7 items-center justify-center rounded text-[#78716c] hover:bg-[#fef2f2] hover:text-[#991b1b] border border-transparent hover:border-[#fecaca] transition-all interactive-press"
            >
              <LogOut className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex flex-1 flex-col overflow-hidden">
        {/* Mobile Top Header */}
        <header className="flex h-14 items-center justify-between border-b border-[#e5e3dc] bg-[#faf9f5] px-4 lg:hidden">
          <button
            onClick={() => setMobileMenuOpen(true)}
            className="rounded p-1.5 text-[#57534e] hover:bg-[#eae8e1] hover:text-[#1c1917]"
          >
            <Menu className="h-5 w-5" />
          </button>
          <div className="flex items-center gap-2">
            <span className="font-editorial text-base font-bold text-[#1c1917]">DocuMind</span>
            <span className="stamp-badge">ARCHIVE</span>
          </div>
          <div className="w-6" />
        </header>

        {/* Child Router Outlet */}
        <main className="flex-1 overflow-y-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
