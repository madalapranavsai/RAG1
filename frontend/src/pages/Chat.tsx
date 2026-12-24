import React, { useState, useEffect, useRef } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  MessageSquare,
  Plus,
  Send,
  Square,
  Trash2,
  BrainCircuit,
  User,
  Sparkles,
  ChevronRight,
  Search,
  Copy,
  Check,
  CornerDownLeft,
  Filter,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type { ChatSession, ChatMessage, A2UIPayload, DocumentItem } from '../types';
import { A2UIRenderer } from '../components/a2ui/A2UIRenderer';
import { MermaidWidget } from '../components/a2ui/MermaidWidget';
import { CitationCardWidget } from '../components/a2ui/CitationCardWidget';

/**
 * Splits plain text children to turn inline citations like [1], [2] into interactive
 * monospace buttons that open the matching source card in CitationCardWidget.
 */
function renderInlineCitations(
  children: React.ReactNode,
  citationCount: number,
  onSelectCitation: (citationIdx: number) => void
): React.ReactNode {
  if (!citationCount) return children;
  return React.Children.map(children, (child) => {
    if (typeof child !== 'string') return child;
    const parts = child.split(/(\[\d+\])/g);
    if (parts.length === 1) return child;
    return parts.map((part, i) => {
      const m = /^\[(\d+)\]$/.exec(part);
      if (!m) return part;
      const num = parseInt(m[1], 10);
      if (num < 1 || num > citationCount) return part;
      return (
        <button
          key={i}
          type="button"
          onClick={() => onSelectCitation(num - 1)}
          title={`Inspect source [${num}]`}
          className="mx-0.5 inline-flex items-center justify-center rounded bg-[#f4f3ee] border border-[#d6d3cd] px-1 py-0 text-[10px] font-mono font-semibold text-[#1c1917] hover:bg-[#1c1917] hover:text-white hover:border-[#1c1917] transition-colors align-baseline cursor-pointer"
        >
          {num}
        </button>
      );
    });
  });
}

export const Chat: React.FC = () => {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputContent, setInputContent] = useState('');
  const [loading, setLoading] = useState(false);
  const [streamStage, setStreamStage] = useState<string | null>(null);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [copiedMsgIdx, setCopiedMsgIdx] = useState<number | null>(null);

  // Document-scoped retrieval state
  const [workspaceDocs, setWorkspaceDocs] = useState<DocumentItem[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [scopePickerOpen, setScopePickerOpen] = useState(false);

  // Inline citation highlight state per message index
  const [activeCitationByMsg, setActiveCitationByMsg] = useState<Record<number, number | null>>({});

  const messagesEndRef = useRef<HTMLDivElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    let cancelled = false;
    const init = async () => {
      try {
        const [sessionsRes, docsRes] = await Promise.all([
          api.chat.listSessions(),
          api.documents.list(),
        ]);
        if (cancelled) return;
        const list = sessionsRes.chats || [];
        setSessions(list);
        if (list.length > 0) {
          setActiveSessionId((prev) => prev || list[0].id);
        }
        const readyDocs = (docsRes.documents || []).filter((d) => d?.status === 'ready');
        setWorkspaceDocs(readyDocs);
      } catch (err) {
        console.error('Failed to initialize chat view:', err);
      } finally {
        if (!cancelled) setSessionsLoading(false);
      }
    };
    init();
    return () => {
      cancelled = true;
      abortControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    if (!activeSessionId) {
      setMessages([]);
      return;
    }
    const fetchMsgs = async () => {
      try {
        const res = await api.chat.getMessages(activeSessionId);
        if (!cancelled) {
          setMessages(res.messages || []);
          setActiveCitationByMsg({});
        }
      } catch (err) {
        console.error('Failed to load messages:', err);
      }
    };
    fetchMsgs();
    return () => {
      cancelled = true;
    };
  }, [activeSessionId]);

  useEffect(() => {
    scrollToBottom();
  }, [messages, loading, streamStage]);

  const handleCreateSession = async () => {
    try {
      const res = await api.chat.createSession();
      const newSession = res.chat;
      setSessions((prev) => [newSession, ...prev]);
      setActiveSessionId(newSession.id);
    } catch (err: any) {
      alert(`Could not create session: ${err?.message}`);
    }
  };

  const handleDeleteSession = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    if (!window.confirm('Delete this conversation dossier?')) return;
    try {
      await api.chat.deleteSession(id);
      const remaining = sessions.filter((s) => s.id !== id);
      setSessions(remaining);
      if (activeSessionId === id) {
        setActiveSessionId(remaining[0]?.id || null);
      }
    } catch (err: any) {
      alert(`Delete failed: ${err?.message}`);
    }
  };

  const toggleDocScope = (docId: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId]
    );
  };

  const handleStopStreaming = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setLoading(false);
    setStreamStage(null);
  };

  const handleSendMessage = async (textToSend?: string) => {
    const text = (textToSend || inputContent).trim();
    if (!text || loading) return;

    let targetSessionId = activeSessionId;
    if (!targetSessionId) {
      try {
        const newSessionRes = await api.chat.createSession();
        targetSessionId = newSessionRes.chat.id;
        setSessions((prev) => [newSessionRes.chat, ...prev]);
        setActiveSessionId(targetSessionId);
      } catch (err: any) {
        alert(`Failed to start session: ${err?.message}`);
        return;
      }
    }

    const tempUserMsg: ChatMessage = {
      role: 'user',
      content: text,
      created_at: new Date().toISOString(),
    };
    const streamingPlaceholder: ChatMessage = {
      role: 'assistant',
      content: '',
      citations: [],
      follow_up_questions: [],
      a2ui_payload: null,
      crag_status: null,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, tempUserMsg, streamingPlaceholder]);
    setInputContent('');
    setLoading(true);
    setStreamStage('Initializing Corrective RAG pipeline...');

    const controller = new AbortController();
    abortControllerRef.current = controller;

    const updateLastAssistant = (updater: (msg: ChatMessage) => ChatMessage) => {
      setMessages((prev) => {
        if (prev.length === 0) return prev;
        const next = [...prev];
        const lastIdx = next.length - 1;
        if (next[lastIdx].role === 'assistant') {
          next[lastIdx] = updater(next[lastIdx]);
        }
        return next;
      });
    };

    try {
      await api.chat.sendMessageStream(targetSessionId, text, {
        documentIds: selectedDocIds.length > 0 ? selectedDocIds : undefined,
        signal: controller.signal,
        onStage: (stageEvt) => {
          setStreamStage(stageEvt.label);
        },
        onCitations: ({ citations, crag_status }) => {
          updateLastAssistant((msg) => ({
            ...msg,
            citations: citations || [],
            crag_status: crag_status || msg.crag_status,
          }));
        },
        onToken: (delta) => {
          setStreamStage(null);
          updateLastAssistant((msg) => ({
            ...msg,
            content: msg.content + delta,
          }));
        },
        onDone: (doneEvt) => {
          updateLastAssistant((msg) => ({
            ...msg,
            content: doneEvt.response || msg.content,
            citations: doneEvt.citations || msg.citations || [],
            follow_up_questions: doneEvt.follow_up_questions || [],
            a2ui_payload: (doneEvt.a2ui_payload as A2UIPayload | null) || null,
            crag_status: doneEvt.crag_status || msg.crag_status,
          }));
          setSessions((prev) =>
            prev.map((s) =>
              s.id === targetSessionId && s.title === 'New Chat'
                ? { ...s, title: text.length > 40 ? `${text.slice(0, 37)}...` : text }
                : s
            )
          );
        },
        onError: (errMsg) => {
          updateLastAssistant((msg) => ({
            ...msg,
            content: msg.content
              ? `${msg.content}\n\n**Stream interrupted:** ${errMsg}`
              : `**Error:** ${errMsg}`,
          }));
        },
      });
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        updateLastAssistant((msg) => ({
          ...msg,
          content: msg.content || `**Error:** ${err?.message || 'Failed to generate response.'}`,
        }));
      }
    } finally {
      abortControllerRef.current = null;
      setLoading(false);
      setStreamStage(null);
    }
  };

  const handleCopyAssistantMessage = (content: string, idx: number) => {
    navigator.clipboard.writeText(content);
    setCopiedMsgIdx(idx);
    setTimeout(() => setCopiedMsgIdx(null), 2000);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if ((e.key === 'Enter' && !e.shiftKey) || (e.key === 'Enter' && (e.metaKey || e.ctrlKey))) {
      e.preventDefault();
      handleSendMessage();
    }
  };

  return (
    <div className="flex h-full w-full overflow-hidden bg-[#faf9f5]">
      {/* Left Archival Thread Index */}
      <div className="hidden md:flex w-72 flex-col border-r border-[#e5e3dc] bg-[#f4f3ee] p-3">
        <button
          onClick={handleCreateSession}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-[#1c1917] hover:bg-[#292524] text-white px-3 py-2.5 text-xs font-semibold shadow-sm transition-all interactive-press mb-3"
        >
          <Plus className="w-4 h-4 text-white" />
          <span>New Inquiry Thread</span>
        </button>

        <div className="flex-1 overflow-y-auto space-y-1">
          <div className="px-2 py-1.5 flex items-center justify-between text-[10px] font-mono font-semibold text-[#78716c] uppercase tracking-wider">
            <span>Dossier Index</span>
            <span>({sessions.length})</span>
          </div>

          {sessionsLoading ? (
            <p className="px-2 py-3 text-xs text-[#a8a29e] font-mono">Loading archive...</p>
          ) : sessions.length === 0 ? (
            <p className="px-2 py-3 text-xs text-[#a8a29e]">No inquiry sessions yet.</p>
          ) : (
            sessions.map((session, sIdx) => {
              const isActive = activeSessionId === session.id;
              const indexStr = String(sIdx + 1).padStart(2, '0');

              return (
                <div
                  key={session.id}
                  onClick={() => setActiveSessionId(session.id)}
                  className={`group flex items-center justify-between rounded-lg px-2.5 py-2 text-xs cursor-pointer transition-all ${
                    isActive
                      ? 'bg-white text-[#1c1917] border border-[#d5d2c7] font-medium shadow-sm'
                      : 'text-[#57534e] hover:bg-[#eae8e1] hover:text-[#1c1917]'
                  }`}
                >
                  <div className="flex items-center gap-2 min-w-0 pr-2">
                    <span className="font-mono text-[10px] text-[#a8a29e] shrink-0">{indexStr}</span>
                    <MessageSquare
                      className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-[#1c1917]' : 'text-[#a8a29e]'}`}
                    />
                    <span className="truncate">{session.title}</span>
                  </div>
                  <button
                    onClick={(e) => handleDeleteSession(session.id, e)}
                    title="Delete thread"
                    className="opacity-0 group-hover:opacity-100 p-1 text-[#a8a29e] hover:text-rose-600 transition-opacity"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* Main Dossier Stream */}
      <div className="flex flex-1 flex-col overflow-hidden">
        {/* Editorial Masthead */}
        <div className="flex h-14 items-center justify-between border-b border-[#e5e3dc] bg-white px-6 gap-3">
          <div className="flex items-center gap-2 min-w-0">
            <span className="font-editorial text-sm font-semibold text-[#1c1917] truncate max-w-sm">
              {sessions.find((s) => s.id === activeSessionId)?.title || 'Research Dossier Assistant'}
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {selectedDocIds.length > 0 && (
              <span className="stamp-badge font-mono text-[10px]">
                SCOPED: {selectedDocIds.length} DOC{selectedDocIds.length > 1 ? 'S' : ''}
              </span>
            )}
            <span className="stamp-badge font-mono text-[10px] flex items-center gap-1.5">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-600" />
              SSE Streaming · Grounded
            </span>
          </div>
        </div>

        {/* Messages Stream */}
        <div className="flex-1 overflow-y-auto p-4 sm:p-8 space-y-6">
          {messages.length === 0 ? (
            <div className="h-full flex flex-col items-center justify-center text-center p-6 max-w-lg mx-auto">
              <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-white border border-[#e5e3dc] text-[#1c1917] mb-4 shadow-sm">
                <BrainCircuit className="h-6 w-6 text-[#1c1917]" />
              </div>
              <h3 className="font-editorial text-xl font-semibold text-[#1c1917] tracking-tight">
                Begin Workspace Inquiry
              </h3>
              <p className="text-xs text-[#57534e] mt-1.5 mb-6 max-w-md leading-relaxed">
                Query your isolated document repository with hybrid retrieval, cross-encoder reranking,
                live streaming synthesis, and clickable inline citations.
              </p>

              <div className="w-full space-y-2 text-left">
                {[
                  'What are the core conclusions and findings in our documents?',
                  'Can you summarize the timeline of key operational milestones?',
                  'Generate a structured comparative table of reported metrics.',
                ].map((promptText, idx) => (
                  <button
                    key={idx}
                    onClick={() => handleSendMessage(promptText)}
                    className="w-full text-left p-3.5 rounded-lg bg-white hover:bg-[#faf9f5] border border-[#e5e3dc] hover:border-[#1c1917] text-xs text-[#44403c] transition-all flex items-center justify-between group shadow-sm interactive-press"
                  >
                    <span>{promptText}</span>
                    <ChevronRight className="w-3.5 h-3.5 text-[#a8a29e] group-hover:text-[#1c1917] transition-colors" />
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg, idx) => {
              const isUser = msg.role === 'user';
              const isLastStreaming = !isUser && loading && idx === messages.length - 1;
              const citationCount = msg.citations?.length || 0;

              return (
                <div
                  key={idx}
                  className={`flex gap-3 max-w-3xl ${
                    isUser ? 'ml-auto flex-row-reverse' : 'mr-auto'
                  }`}
                >
                  {/* Avatar */}
                  <div
                    className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-xs font-semibold ${
                      isUser
                        ? 'bg-[#1c1917] text-white'
                        : 'bg-white text-[#1c1917] border border-[#e5e3dc]'
                    }`}
                  >
                    {isUser ? (
                      <User className="w-3.5 h-3.5" />
                    ) : (
                      <BrainCircuit className={`w-3.5 h-3.5 ${isLastStreaming ? 'animate-pulse' : ''}`} />
                    )}
                  </div>

                  {/* Bubble Container */}
                  <div
                    className={`flex flex-col min-w-0 ${
                      isUser ? 'items-end' : 'items-start'
                    } max-w-2xl`}
                  >
                    <div
                      className={`rounded-xl p-4 sm:p-5 text-xs leading-relaxed ${
                        isUser
                          ? 'bg-[#1c1917] text-[#faf9f5] shadow-sm'
                          : 'paper-sheet border border-[#e5e3dc] text-[#292524] bg-white'
                      }`}
                    >
                      {/* Top Action Header on Assistant Response */}
                      {!isUser && (
                        <div className="flex items-center justify-between border-b border-[#e5e3dc] pb-2 mb-3 gap-2">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-[10px] font-mono font-bold uppercase tracking-wider text-[#78716c]">
                              DocuMind Archive // Synthesis
                            </span>
                            {msg.crag_status && msg.crag_status.rewritten && (
                              <span className="inline-flex items-center gap-1 rounded bg-[#f4f3ee] border border-[#e5e3dc] px-1.5 py-0.5 text-[9px] text-[#44403c] font-mono">
                                <Search className="w-2.5 h-2.5 text-[#78716c] shrink-0" />
                                <span>CRAG Rewritten</span>
                              </span>
                            )}
                            {msg.crag_status &&
                              (msg.crag_status.retrieval_mode === 'hybrid' || msg.crag_status.reranked) && (
                                <span className="inline-flex items-center gap-1 rounded bg-[#f4f3ee] border border-[#e5e3dc] px-1.5 py-0.5 text-[9px] text-[#44403c] font-mono uppercase">
                                  {msg.crag_status.retrieval_mode === 'hybrid' ? 'Hybrid' : 'Vector'}
                                  {msg.crag_status.reranked ? ' · Reranked' : ''}
                                </span>
                              )}
                          </div>
                          {msg.content && (
                            <button
                              onClick={() => handleCopyAssistantMessage(msg.content, idx)}
                              title="Copy response text"
                              className="flex items-center gap-1 px-2 py-0.5 rounded text-[11px] text-[#78716c] hover:text-[#1c1917] hover:bg-[#f4f3ee] transition-colors shrink-0"
                            >
                              {copiedMsgIdx === idx ? (
                                <>
                                  <Check className="w-3 h-3 text-emerald-600" />
                                  <span className="text-emerald-700 font-medium">Copied</span>
                                </>
                              ) : (
                                <>
                                  <Copy className="w-3 h-3" />
                                  <span>Copy</span>
                                </>
                              )}
                            </button>
                          )}
                        </div>
                      )}

                      {/* Live CRAG Stage Banner while awaiting first token */}
                      {isLastStreaming && streamStage && !msg.content && (
                        <div className="flex items-center gap-2.5 py-1 text-xs text-[#57534e] font-mono">
                          <span className="w-2 h-2 rounded-full bg-[#1c1917] animate-ping shrink-0" />
                          <span>{streamStage}</span>
                        </div>
                      )}

                      {/* Markdown body with inline clickable citations + A2UI & Mermaid block execution */}
                      {msg.content && (
                        <div
                          className={`prose ${
                            isUser ? 'text-white' : 'prose-stone'
                          } max-w-none text-xs leading-relaxed`}
                        >
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            components={{
                              p: ({ children }) => (
                                <p>
                                  {!isUser
                                    ? renderInlineCitations(children, citationCount, (cIdx) =>
                                        setActiveCitationByMsg((prev) => ({ ...prev, [idx]: cIdx }))
                                      )
                                    : children}
                                </p>
                              ),
                              li: ({ children }) => (
                                <li>
                                  {!isUser
                                    ? renderInlineCitations(children, citationCount, (cIdx) =>
                                        setActiveCitationByMsg((prev) => ({ ...prev, [idx]: cIdx }))
                                      )
                                    : children}
                                </li>
                              ),
                              code: ({ className, children, ...props }) => {
                                const match = /language-(\w+)/.exec(className || '');
                                const lang = match ? match[1] : '';

                                if (lang === 'a2ui') {
                                  if (isLastStreaming) {
                                    return (
                                      <div className="my-2 rounded-lg border border-[#e5e3dc] bg-[#faf9f5] px-3 py-2 font-mono text-[10px] text-[#78716c]">
                                        Rendering analytical figure...
                                      </div>
                                    );
                                  }
                                  try {
                                    const parsed = JSON.parse(String(children).trim());
                                    return <A2UIRenderer payload={parsed} />;
                                  } catch {
                                    return null;
                                  }
                                }

                                if (lang === 'mermaid') {
                                  if (isLastStreaming) {
                                    return (
                                      <div className="my-2 rounded-lg border border-[#e5e3dc] bg-[#faf9f5] px-3 py-2 font-mono text-[10px] text-[#78716c]">
                                        Drafting architecture diagram...
                                      </div>
                                    );
                                  }
                                  return <MermaidWidget definition={String(children).trim()} />;
                                }

                                return (
                                  <code className={`${className || ''} font-mono text-[11px]`} {...props}>
                                    {children}
                                  </code>
                                );
                              },
                            }}
                          >
                            {msg.content}
                          </ReactMarkdown>
                        </div>
                      )}

                      {/* Generative A2UI Widget if not already inlined in the markdown */}
                      {!isLastStreaming &&
                        msg.a2ui_payload &&
                        !msg.content.includes('```a2ui') &&
                        !msg.content.includes('```mermaid') && (
                          <A2UIRenderer payload={msg.a2ui_payload} />
                        )}

                      {/* Grounded Citations Drawer */}
                      {msg.citations && msg.citations.length > 0 && (
                        <CitationCardWidget
                          citations={msg.citations}
                          activeIndex={activeCitationByMsg[idx] ?? null}
                          onActiveIndexChange={(cIdx) =>
                            setActiveCitationByMsg((prev) => ({ ...prev, [idx]: cIdx }))
                          }
                        />
                      )}
                    </div>

                    {/* Follow-up Question Suggestions */}
                    {!isLastStreaming &&
                      msg.follow_up_questions &&
                      msg.follow_up_questions.length > 0 && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          {msg.follow_up_questions.map((fq, fqIdx) => (
                            <button
                              key={fqIdx}
                              onClick={() => handleSendMessage(fq)}
                              className="inline-flex items-center gap-1.5 rounded-full bg-white border border-[#e5e3dc] px-3 py-1 text-[11px] font-medium text-[#44403c] hover:border-[#1c1917] hover:text-[#1c1917] transition-all shadow-sm interactive-press"
                            >
                              <Sparkles className="w-3 h-3 text-[#78716c]" />
                              <span>{fq}</span>
                            </button>
                          ))}
                        </div>
                      )}
                  </div>
                </div>
              );
            })
          )}

          <div ref={messagesEndRef} />
        </div>

        {/* Input Composer with Document Scope Filter */}
        <div className="border-t border-[#e5e3dc] bg-white p-4">
          <div className="max-w-3xl mx-auto space-y-2">
            {/* Document Scope Selector Bar */}
            {workspaceDocs.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setScopePickerOpen((prev) => !prev)}
                  className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[10px] font-mono uppercase tracking-wider transition-all ${
                    selectedDocIds.length > 0
                      ? 'bg-[#1c1917] text-white border-[#1c1917]'
                      : 'bg-[#faf9f5] text-[#57534e] border-[#e5e3dc] hover:border-[#1c1917]'
                  }`}
                >
                  <Filter className="w-3 h-3" />
                  <span>
                    {selectedDocIds.length === 0
                      ? `Scope: All Docs (${workspaceDocs.length})`
                      : `Scoped to ${selectedDocIds.length} Doc${selectedDocIds.length > 1 ? 's' : ''}`}
                  </span>
                </button>

                {selectedDocIds.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setSelectedDocIds([])}
                    className="inline-flex items-center gap-1 rounded-md border border-[#e5e3dc] bg-white px-2 py-1 text-[10px] font-mono text-[#78716c] hover:text-[#1c1917]"
                  >
                    <X className="w-3 h-3" />
                    Clear
                  </button>
                )}

                {scopePickerOpen && (
                  <div className="w-full mt-1 flex flex-wrap gap-1.5 p-2.5 rounded-lg border border-[#e5e3dc] bg-[#faf9f5]">
                    {workspaceDocs.map((doc) => {
                      const active = selectedDocIds.includes(doc.id);
                      return (
                        <button
                          key={doc.id}
                          type="button"
                          onClick={() => toggleDocScope(doc.id)}
                          className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] transition-all ${
                            active
                              ? 'bg-[#1c1917] text-white border-[#1c1917] font-medium'
                              : 'bg-white text-[#44403c] border-[#d6d3cd] hover:border-[#1c1917]'
                          }`}
                        >
                          <span className="truncate max-w-[180px]">{doc.title}</span>
                          {active && <Check className="w-3 h-3 shrink-0" />}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            <div className="relative flex items-center">
              <textarea
                rows={1}
                value={inputContent}
                onChange={(e) => setInputContent(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask an analytical question regarding your uploaded documents..."
                className="w-full resize-none rounded-xl bg-[#faf9f5] border border-[#d5d2c7] pl-4 pr-12 py-3 text-xs text-[#1c1917] placeholder-[#a8a29e] focus:outline-none focus:border-[#1c1917] focus:bg-white transition-all shadow-inner"
              />
              {loading ? (
                <button
                  type="button"
                  onClick={handleStopStreaming}
                  title="Stop generation"
                  className="absolute right-2.5 flex h-7 w-7 items-center justify-center rounded-lg bg-[#991b1b] hover:bg-[#7f1d1d] text-white transition-all shadow-sm interactive-press"
                >
                  <Square className="w-3 h-3 fill-current" />
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => handleSendMessage()}
                  disabled={!inputContent.trim()}
                  className="absolute right-2.5 flex h-7 w-7 items-center justify-center rounded-lg bg-[#1c1917] hover:bg-[#292524] text-white disabled:opacity-30 disabled:hover:bg-[#1c1917] transition-all shadow-sm interactive-press"
                >
                  <Send className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <div className="flex items-center justify-between text-[10px] text-[#a8a29e] px-1 font-mono">
              <div className="flex items-center gap-1.5">
                <span className="px-1.5 py-0.5 rounded bg-[#f4f3ee] border border-[#e5e3dc] text-[#57534e]">
                  Enter
                </span>
                <span>to send</span>
                <span className="mx-0.5">·</span>
                <span className="px-1.5 py-0.5 rounded bg-[#f4f3ee] border border-[#e5e3dc] text-[#57534e]">
                  Shift + Enter
                </span>
                <span>for newline</span>
              </div>
              <div className="hidden sm:flex items-center gap-1 text-[#78716c]">
                <CornerDownLeft className="w-3 h-3 text-[#a8a29e]" />
                <span>DocuMind Streaming CRAG</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
