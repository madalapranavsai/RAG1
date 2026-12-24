import type {
  User,
  WorkspaceSummary,
  DocumentItem,
  DocumentUploadResponse,
  ChunkMatch,
  ChatSession,
  ChatMessage,
  UsageStats,
  EvalReport,
  DatasetSuiteInfo,
  Citation,
  CragStatus,
  A2UIPayload,
} from '../types';

const API_BASE = '/api';

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...(options.headers || {}),
    },
    credentials: 'include',
  });

  if (response.status === 401) {
    // Clear any legacy localStorage token from earlier builds
    localStorage.removeItem('documind_token');
    if (!window.location.pathname.startsWith('/login') && !window.location.pathname.startsWith('/signup')) {
      window.location.href = '/login';
    }
  }

  if (!response.ok) {
    let errorMsg = `Error: ${response.statusText}`;
    try {
      const errorData = await response.json();
      errorMsg = errorData.detail || errorData.message || errorMsg;
    } catch {
      // ignore non-JSON error bodies
    }
    throw new Error(errorMsg);
  }

  return response.json();
}

export const api = {
  auth: {
    login: async (email: string, password: string) => {
      // Session is stored in an HTTP-only cookie set by the backend
      localStorage.removeItem('documind_token');
      return request<{ success: boolean; token?: string }>('/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });
    },
    signup: async (email: string, password: string) => {
      return request<{ success: boolean; message: string; session_active: boolean }>('/auth/signup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });
    },
    logout: async () => {
      localStorage.removeItem('documind_token');
      return request<{ success: boolean }>('/auth/logout', { method: 'POST' });
    },
    getMe: async (): Promise<User> => {
      return request<User>('/auth/me');
    },
  },

  documents: {
    list: async (): Promise<{ documents: DocumentItem[] }> => {
      return request<{ documents: DocumentItem[] }>('/documents');
    },
    upload: async (file: File): Promise<DocumentUploadResponse> => {
      const formData = new FormData();
      formData.append('file', file);
      return request<DocumentUploadResponse>('/documents/upload', {
        method: 'POST',
        body: formData,
      });
    },
    delete: async (id: string): Promise<{ success: boolean }> => {
      return request<{ success: boolean }>(`/documents/${id}`, {
        method: 'DELETE',
      });
    },
    search: async (
      query: string,
      matchThreshold = 0.2,
      matchCount = 5,
      useReranker = true
    ): Promise<{
      query: string;
      total_matches: number;
      retrieval_mode?: string;
      reranked?: boolean;
      matches: ChunkMatch[];
    }> => {
      return request('/documents/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query,
          match_threshold: matchThreshold,
          match_count: matchCount,
          use_reranker: useReranker,
        }),
      });
    },
  },

  chat: {
    listSessions: async (): Promise<{ chats: ChatSession[] }> => {
      return request<{ chats: ChatSession[] }>('/chat/sessions');
    },
    createSession: async (): Promise<{ chat: ChatSession }> => {
      return request<{ chat: ChatSession }>('/chat/sessions', {
        method: 'POST',
      });
    },
    deleteSession: async (id: string): Promise<{ success: boolean }> => {
      return request<{ success: boolean }>(`/chat/sessions/${id}`, {
        method: 'DELETE',
      });
    },
    getMessages: async (chatId: string): Promise<{ messages: ChatMessage[] }> => {
      return request<{ messages: ChatMessage[] }>(`/chat/sessions/${chatId}/messages`);
    },
    sendMessage: async (
      chatId: string,
      content: string,
      documentIds?: string[]
    ): Promise<{
      success: boolean;
      response: string;
      citations: any[];
      follow_up_questions?: string[];
      a2ui_payload?: any;
      crag_status?: any;
    }> => {
      return request(`/chat/sessions/${chatId}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          content,
          ...(documentIds && documentIds.length > 0 ? { document_ids: documentIds } : {}),
        }),
      });
    },
    sendMessageStream: async (
      chatId: string,
      content: string,
      callbacks: {
        documentIds?: string[];
        signal?: AbortSignal;
        onStage?: (stage: { stage: string; label: string; search_query?: string }) => void;
        onCitations?: (data: { citations: Citation[]; crag_status?: CragStatus | null }) => void;
        onToken?: (delta: string) => void;
        onDone?: (data: {
          response: string;
          citations: Citation[];
          follow_up_questions?: string[];
          a2ui_payload?: A2UIPayload | null;
          crag_status?: CragStatus | null;
        }) => void;
        onError?: (message: string) => void;
      }
    ): Promise<void> => {
      const response = await fetch(`${API_BASE}/chat/sessions/${chatId}/messages/stream`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        signal: callbacks.signal,
        body: JSON.stringify({
          content,
          ...(callbacks.documentIds && callbacks.documentIds.length > 0
            ? { document_ids: callbacks.documentIds }
            : {}),
        }),
      });

      if (response.status === 401) {
        localStorage.removeItem('documind_token');
        if (!window.location.pathname.startsWith('/login') && !window.location.pathname.startsWith('/signup')) {
          window.location.href = '/login';
        }
        throw new Error('Authentication required.');
      }

      if (!response.ok || !response.body) {
        let errorMsg = `Error: ${response.statusText}`;
        try {
          const errJson = await response.json();
          errorMsg = errJson.detail || errJson.message || errorMsg;
        } catch {
          // ignore
        }
        throw new Error(errorMsg);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const frames = buffer.split('\n\n');
        buffer = frames.pop() || '';

        for (const frame of frames) {
          const dataLines = frame
            .split('\n')
            .filter((line) => line.startsWith('data:'))
            .map((line) => line.slice(5).trim());
          if (dataLines.length === 0) continue;

          try {
            const event = JSON.parse(dataLines.join('\n'));
            if (event.type === 'stage') {
              callbacks.onStage?.(event);
            } else if (event.type === 'citations') {
              callbacks.onCitations?.(event);
            } else if (event.type === 'token' && typeof event.delta === 'string') {
              callbacks.onToken?.(event.delta);
            } else if (event.type === 'done') {
              callbacks.onDone?.(event);
            } else if (event.type === 'error') {
              callbacks.onError?.(event.message || 'Streaming error occurred.');
            }
          } catch {
            // ignore malformed keepalive lines
          }
        }
      }
    },
  },

  workspaces: {
    list: async (): Promise<{ active_workspace_id: string | null; workspaces: WorkspaceSummary[] }> => {
      return request('/workspaces');
    },
    create: async (name: string): Promise<{ success: boolean; workspace: WorkspaceSummary }> => {
      return request('/workspaces', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name }),
      });
    },
    switch: async (workspaceId: string): Promise<{ success: boolean; workspace: WorkspaceSummary }> => {
      return request(`/workspaces/${workspaceId}/switch`, {
        method: 'POST',
      });
    },
    addMember: async (
      workspaceId: string,
      email: string,
      role: 'owner' | 'member' = 'member'
    ): Promise<{ success: boolean; email: string; role: string }> => {
      return request(`/workspaces/${workspaceId}/members`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, role }),
      });
    },
  },

  usage: {
    getStats: async (): Promise<UsageStats> => {
      return request<UsageStats>('/usage/stats');
    },
  },

  evals: {
    listDatasets: async (): Promise<{ suites: DatasetSuiteInfo[] }> => {
      return request<{ suites: DatasetSuiteInfo[] }>('/evals/datasets');
    },
    getLatest: async (): Promise<EvalReport> => {
      return request<EvalReport>('/evals/latest');
    },
    trigger: async (
      sampleSize = 5,
      suite = 'all'
    ): Promise<{ status: string; suite?: string; message: string }> => {
      return request<{ status: string; suite?: string; message: string }>(
        `/evals/trigger?sample_size=${encodeURIComponent(sampleSize)}&suite=${encodeURIComponent(suite)}`,
        { method: 'POST' }
      );
    },
    getStatus: async (): Promise<{ is_running: boolean; last_error?: string | null }> => {
      return request<{ is_running: boolean; last_error?: string | null }>('/evals/status');
    },
  },
};
