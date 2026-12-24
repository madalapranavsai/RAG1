export interface WorkspaceSummary {
  id: string;
  name: string;
  role: string;
}

export interface User {
  id: string;
  email: string;
  workspace_id: string | null;
  workspace_name: string;
  role: string;
  workspaces?: WorkspaceSummary[];
}

export interface DocumentItem {
  id: string;
  title: string;
  file_name: string;
  file_type: string;
  file_size: number;
  total_chunks: number;
  status: string;
  error_message?: string | null;
  created_at: string;
  metadata?: Record<string, any>;
}

export interface DocumentUploadResponse {
  success: boolean;
  document_id: string;
  title: string;
  status: string;
  file_size: number;
}

export interface ChunkMatch {
  id: string;
  document_id: string;
  document_title?: string;
  content: string;
  source_page?: number | null;
  source_label?: string | null;
  similarity: number;
  rerank_score?: number;
  rerank_confidence?: number;
  rrf_score?: number;
  retrieval_mode?: string;
}

export interface Citation {
  id?: string;
  document_id?: string;
  document_title?: string;
  content: string;
  source_page?: number | null;
  source_label?: string | null;
  similarity?: number;
  rerank_confidence?: number;
}

export interface A2UIMetric {
  label: string;
  value: string | number;
  change?: string;
  trend?: 'up' | 'down' | 'neutral';
}

export interface A2UIPayload {
  type: 'metric_card' | 'table' | 'bar_chart' | 'line_chart' | 'mermaid' | 'timeline';
  title?: string;
  metrics?: A2UIMetric[];
  headers?: string[];
  rows?: (string | number)[][];
  labels?: string[];
  datasets?: {
    label: string;
    data: number[];
    backgroundColor?: string | string[];
    borderColor?: string | string[];
  }[];
  definition?: string;
  events?: {
    date: string;
    title: string;
    description: string;
  }[];
}

export interface CragStatus {
  search_query?: string;
  rewritten?: boolean;
  chunks_retrieved?: number;
  chunks_retained?: number;
  grade?: string;
  retrieval_mode?: string;
  reranked?: boolean;
}

export interface ChatMessage {
  id?: string;
  chat_id?: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  citations?: Citation[];
  a2ui_payload?: A2UIPayload | null;
  created_at?: string;
  follow_up_questions?: string[];
  crag_status?: CragStatus | null;
}

export interface ChatSession {
  id: string;
  workspace_id: string;
  user_id: string;
  title: string;
  created_at: string;
}

export interface UsageStats {
  workspace: {
    id: string;
    name: string;
    created_at: string;
  };
  metrics: {
    total_documents: number;
    total_chunks: number;
    total_tokens_used: number;
    prompt_tokens: number;
    completion_tokens: number;
  };
  limits?: {
    max_documents: number;
    max_chunks: number;
    max_tokens: number;
  };
  recent_events: {
    id: string;
    event_type: string;
    quantity: number;
    created_at: string;
    metadata?: Record<string, any>;
  }[];
}

export interface EvalMetricSummary {
  composite_score: number;
  avg_faithfulness: number;
  avg_answer_relevance: number;
  avg_context_relevance: number;
  avg_fact_recall: number;
  avg_retrieval_recall?: number;
  crag_accuracy: number;
  avg_latency_ms: number;
}

export interface DatasetSuiteInfo {
  id: string;
  name: string;
  description: string;
  case_count: number;
  distractor_count: number;
  categories: string[];
  difficulties: {
    easy: number;
    medium: number;
    hard: number;
  };
}

export interface EvalResult {
  id: string;
  suite?: string;
  category: string;
  difficulty?: string;
  question: string;
  search_query: string;
  actual_answer: string;
  ground_truth: string;
  crag_grade: string;
  expected_crag: string;
  crag_correct: boolean;
  latency_ms: number;
  scores: {
    faithfulness: number | null;
    answer_relevance: number | null;
    context_relevance: number | null;
    fact_recall: number;
    retrieval_recall?: number;
  };
  reasoning?: {
    faithfulness?: string;
    answer_relevance?: string;
  };
}

export interface EvalReport {
  timestamp: string;
  suite?: string;
  mode?: string;
  sample_count: number;
  fail_under_threshold: number;
  passed: boolean;
  metrics: EvalMetricSummary;
  results: EvalResult[];
}
