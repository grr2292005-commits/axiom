export interface Campaign {
  id: number;
  name: string;
  description: string;
  offer_summary: string;
  target_industries: string[];
  target_role_keywords: string[];
  target_departments: string[];
  negative_role_keywords: string[];
  weights_json: Record<string, number>;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface OverviewResponse {
  active_campaign: { id: number; name: string } | null;
  metrics: {
    total_companies: number;
    complete_companies: number;
    total_people: number;
    discovered_emails: number;
    personal_discovered_emails: number;
    role_discovered_emails: number;
    inferred_emails: number;
    suppressed_emails: number;
    total_sources: number;
    total_claims: number;
    evidence_coverage_pct: number;
    active_jobs: number;
    failed_jobs: number;
    critical_leads: number;
    high_leads: number;
  };
  recent_batches: Array<{
    id: number;
    name: string;
    status: string;
    source_filename: string;
    total_domains: number;
    completed_domains: number;
    failed_domains: number;
    created_at: string;
  }>;
}

export interface DecisionMaker {
  person_id: number;
  company_id: number;
  company_name: string;
  canonical_domain: string;
  full_name: string;
  title: string;
  department: string;
  seniority: string;
  email_id: number | null;
  email: string | null;
  email_type: "discovered" | "inferred" | "unknown" | "suppressed";
  is_role_address: boolean;
  pattern_used: string;
  verification_status: string;
  authority_score: number;
  service_relevance_score: number;
  company_fit_score: number;
  evidence_score: number;
  contact_confidence_score: number;
  overall_score: number;
  outreach_priority: "critical" | "high" | "medium" | "low";
  rationale: string;
  source_urls: string[];
  evidence_excerpt: string;
  profile_urls: Record<string, string>;
  last_checked: string;
}

export interface CompanyItem {
  id: number;
  name: string;
  canonical_domain: string;
  website_url: string;
  industry: string;
  business_model: string;
  location: string;
  company_fit_score: number | null;
  summary: string;
  research_status: string;
  social_links: Record<string, string>;
  tech_signals: string[];
  people_count: number;
  discovered_emails: number;
  inferred_emails: number;
  sources_count: number;
  learned_pattern: string | null;
  last_researched_at: string | null;
}

export interface CrawlJobItem {
  id: number;
  batch_id: number | null;
  company_id: number | null;
  input_domain: string;
  status: string;
  stage: string;
  provider: string;
  pages_crawled: number;
  people_found: number;
  emails_discovered: number;
  emails_inferred: number;
  retry_count: number;
  error_message: string;
  logs: string[];
  duration_ms: number;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface SystemStatus {
  database: string;
  queue_mode: string;
  crawler_default: string;
  firecrawl_reachable: boolean;
  searxng_reachable: boolean;
  serper_configured: boolean;
  llm_enabled: boolean;
  llm_local_reachable: boolean;
  llm_model: string;
  openrouter_configured: boolean;
  smtp_probe_enabled: boolean;
  pattern_min_support: number;
  notes: string[];
  extras: Record<string, unknown>;
}

export interface PersonEvidence {
  person: {
    id: number;
    full_name: string;
    profile_urls: Record<string, string>;
    identity_confidence: number;
  };
  company: {
    id: number;
    name: string;
    canonical_domain: string;
    industry: string;
    summary: string;
  } | null;
  employments: Array<{
    title: string;
    department: string;
    seniority: string;
    is_current: boolean;
    company_name: string;
    company_domain: string;
    confidence: number;
    excerpt: string;
    observed_at: string;
    source: {
      url: string;
      page_title: string;
      crawl_provider: string;
      retrieved_at: string;
    } | null;
  }>;
  emails: Array<{
    id: number;
    address: string;
    classification: string;
    pattern_used: string;
    pattern_support_count: number;
    is_role_address: boolean;
    is_suppressed: boolean;
    suppression_reason: string;
    verification_status: string;
    contact_confidence: number;
    association_note: string;
    first_seen_at: string;
    last_checked_at: string | null;
    source_url: string | null;
    verifications: Array<{
      syntax_ok: boolean;
      dns_ok: boolean;
      mx_ok: boolean;
      mx_records: string[];
      mail_provider: string;
      is_disposable: boolean;
      is_role_address: boolean;
      smtp_status: string;
      catch_all_status: string;
      external_status?: string;
      final_status: string;
      provider: string;
      raw_result: Record<string, unknown>;
      checked_at: string;
    }>;
  }>;
  claims: Array<{
    claim_type: string;
    claim_value: string;
    excerpt: string;
    extraction_method: string;
    confidence: number;
    source_url: string | null;
    observed_at: string;
  }>;
  score: {
    campaign_name: string;
    overall_score: number;
    outreach_priority: string;
    rationale: string;
    breakdown: Record<string, { score: number; weight: number; reason: string }>;
    calculated_at: string;
  } | null;
}

export interface CompanyDetail {
  company: {
    id: number;
    name: string;
    canonical_domain: string;
    website_url: string;
    industry: string;
    business_model: string;
    location: string;
    size_indicator: string;
    summary: string;
    description: string;
    services: string[];
    social_links: Record<string, string>;
    tech_signals: string[];
    research_status: string;
    last_researched_at: string | null;
  };
  domains: Array<{ input_domain: string; domain: string; relationship_type: string; resolved_url: string }>;
  patterns: Array<{
    domain: string;
    pattern: string;
    support_count: number;
    total_samples: number;
    consistency_score: number;
    sample_emails: string[];
    exceptions: string[];
  }>;
  signals: Array<{ signal_type: string; label: string; summary: string; observed_at: string }>;
  people: Array<{
    person_id: number;
    full_name: string;
    title: string;
    department: string;
    seniority: string;
    confidence: number;
    excerpt: string;
  }>;
  emails: Array<{
    id: number;
    address: string;
    classification: string;
    is_role_address: boolean;
    pattern_used: string;
    verification_status: string;
    contact_confidence: number;
    person_id: number | null;
    association_note: string;
  }>;
  sources: Array<{
    id: number;
    url: string;
    source_type: string;
    page_title: string;
    crawl_provider: string;
    http_status: number | null;
    excerpt: string;
    retrieved_at: string;
  }>;
}

export interface LookupPerson {
  person_id: number;
  company_id: number;
  full_name: string;
  title: string;
  department: string;
  seniority: string;
  email_id: number | null;
  email: string | null;
  email_type: "discovered" | "inferred" | "unknown" | "suppressed";
  is_role_address: boolean;
  is_high_quality_contact?: boolean;
  quality_reason?: string;
  pattern_used: string;
  pattern_support_count?: number;
  verification_status: string;
  verification_detail?: {
    syntax_ok: boolean;
    dns_ok: boolean;
    mx_ok: boolean;
    mail_provider: string;
    is_disposable: boolean;
    smtp_status: string;
    catch_all_status: string;
    external_status?: string;
    verification_source?: string;
    pingutil?: {
      ok: boolean;
      source: string;
      status?: string;
      reason?: string;
      score?: number | null;
      did_you_mean?: string | null;
      cached?: boolean;
      error?: string;
      error_message?: string;
    } | null;
    has_spf: boolean;
    has_dmarc: boolean;
    dmarc_policy?: string;
    verified_checks?: string[];
    unverified_checks?: string[];
    limitation: string;
    checked_at: string;
  } | null;
  contact_confidence_score: number;
  authority_score: number;
  service_relevance_score: number;
  company_fit_score: number;
  evidence_score: number;
  overall_score: number;
  outreach_priority: "critical" | "high" | "medium" | "low";
  rationale: string;
  source_urls: string[];
  evidence_excerpt: string;
  profile_urls: Record<string, string>;
  last_checked: string;
  name_match: "exact" | "partial" | null;
  name_match_score: number;
}

export interface LookupResults {
  campaign: { id: number; name: string } | null;
  query: { domain: string; person_name: string | null };
  person_not_found: boolean;
  providers_used?: string[];
  extraction_method?: "llm_local" | "llm_openrouter" | "heuristic" | string;
  extraction_methods?: string[];
  company: {
    id: number;
    name: string;
    canonical_domain: string;
    website_url: string;
    industry: string;
    business_model: string;
    location: string;
    summary: string;
    social_links: Record<string, string>;
    tech_signals: string[];
    research_status: string;
    sources_count: number;
    last_researched_at: string | null;
  };
  email_patterns: Array<{
    domain: string;
    pattern: string;
    support_count: number;
    total_samples: number;
    consistency_score: number;
    sample_emails: string[];
    exceptions: string[];
  }>;
  decision_makers: LookupPerson[];
  role_emails: Array<{
    id: number;
    address: string;
    classification: string;
    verification_status: string;
    contact_confidence: number;
    mail_provider?: string;
    smtp_status?: string;
    catch_all_status?: string;
    limitation?: string;
    source_url: string | null;
    last_checked_at: string | null;
  }>;
  external_mentions?: Array<{
    title: string;
    url: string;
    snippet: string;
    provider: string;
    domain: string;
  }>;
  stats: {
    people_count: number;
    discovered_personal: number;
    inferred_personal: number;
    role_emails_count: number;
    sources_count: number;
    external_mentions_count?: number;
  };
}

export interface LookupStartResponse {
  status: "cached" | "queued";
  job_id: number | null;
  domain: string;
  person_name: string | null;
  dispatch_mode?: string;
  results: LookupResults | null;
}

export interface LookupStatusResponse {
  job_id: number;
  domain: string;
  status: string;
  stage: string;
  provider: string;
  pages_crawled: number;
  people_found: number;
  emails_discovered: number;
  emails_inferred: number;
  duration_ms: number;
  error_message: string;
  logs: string[];
  results: LookupResults | null;
}
