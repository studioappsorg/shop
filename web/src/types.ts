/** Shapes returned by the Shop API (the parts the web app uses). */

export interface User {
  id: string;
  email: string;
  name: string;
  created_at: string;
  last_login_at: string | null;
  is_admin: boolean;
}

export type Role = 'owner' | 'user';

export interface AccountSummary {
  id: string;
  name: string;
  status: 'active' | 'suspended';
  role: Role;
}

export interface Session {
  user: User;
  csrf_token: string;
  accounts: AccountSummary[];
  account: AccountSummary | null;
}

export interface AuthStatus {
  setup_required: boolean;
  /** Behind StudioHub: no setup or login screens here. */
  hub?: boolean;
  user: Session | null;
}

/** Someone on the staff who can open this account. */
export interface Member {
  id: string;
  email: string;
  name: string;
  role: Role;
  created_at: string;
  last_login_at: string | null;
  /** False for someone StudioHub no longer gives Shop: their records keep their name. */
  active?: boolean;
}

export interface AdminAccount {
  id: string;
  name: string;
  status: 'active' | 'suspended';
  created_at: string;
  owners: string[];
  logins: number;
  orders: number;
  bytes: number;
}

export interface ApiKey {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
}

export interface GeneralSettings {
  timezone: string;
  currency: string;
  week_starts: number;
  date_format: '' | 'dmy' | 'mdy' | 'ymd';
}

export interface AccountSettings {
  general: GeneralSettings;
  role_names: Record<Role, string>;
  /** Fields StudioHub looks after, with where in the hub to change each. */
  locked: Record<string, string>;
}

export interface SmtpSettings {
  host: string;
  port: number;
  username: string;
  security: 'starttls' | 'tls' | 'none';
  from_name: string;
  from_email: string;
  password_set: boolean;
  configured: boolean;
  /** Behind StudioHub: whether the hub sends Shop's own email, and from what address. */
  hub: { through_hub: boolean; change_url: string; from_name: string; from_email: string };
}


export interface FileStorage {
  endpoint: string; bucket: string; region: string; access_key: string; secret_set: boolean; configured: boolean; by_server: boolean;
}

export interface FileInfo { id: string; title: string; filename: string; size: number; content_type?: string; created_at?: string }

// ---------------------------------------------------------------------------
// Products

export interface Picture { id: string; url: string; width: number; height: number; srcset: string; small: string }
export interface ProductPicture extends Picture { alt: string; dark: Picture | null }

export type Status = 'draft' | 'live' | 'sold_out' | 'archived';
export type Delivery = 'download' | 'made' | 'access' | 'arranged';

export type SectionKind = 'text' | 'table' | 'files';
export interface Section {
  title: string; kind: SectionKind; agree: boolean;
  content: { body?: string; columns?: string[]; rows?: string[][]; note?: string; files?: string[] };
}
export interface ProductSection extends Section { shared_id: string | null }
export interface SharedSection extends Section { id: string; products: number }

export type QuestionKind = 'text' | 'long' | 'choice' | 'tick' | 'number' | 'date' | 'time' | 'place' | 'email' | 'phone' | 'picture';
export interface Question {
  key: string; label: string; kind: QuestionKind; help: string; required: boolean; options: string[]; unknown: boolean; most: number;
}

export type StartingSet =
  | { id: string; name: string; own: boolean; kind: 'sections'; content: Section[] }
  | { id: string; name: string; own: boolean; kind: 'questions'; content: Question[] };

export interface ProductBrief {
  id: string; slug: string; name: string; summary: string; category: string; label: string; price: number; status: Status;
  delivery: Delivery; join_url: string; picture: ProductPicture | null; position: number; sold: number; personal: boolean;
}

export interface Product extends Omit<ProductBrief, 'sold'> {
  description: string; delivery_note: string; member_product: string; most: number; giftable: boolean; questions: Question[];
  pictures: ProductPicture[]; sections: ProductSection[]; files: FileInfo[]; missing: string[]; url: string;
}

// ---------------------------------------------------------------------------
// Orders

export type ItemStatus = 'waiting' | 'making' | 'ready' | 'delivered' | 'refunded';

export interface OrderBrief {
  id: string; number: number; status: 'pending' | 'paid' | 'completed' | 'refunded' | 'disputed' | 'started' | 'failed';
  email: string; name: string; total: number; currency: string; refunded: number; provider: string; created_at: string;
  paid_at: string | null; test: boolean;
  items: Array<{ id: string; name: string; quantity: number; status: ItemStatus; delivery: Delivery; gift: boolean; check_place: boolean; trouble: string }>;
}

export interface Answer { key: string; label: string; kind: QuestionKind; value: unknown; words: string }

export interface OrderItem {
  id: string; product_id: string; name: string; price: number; quantity: number; paid: number; delivery: Delivery; status: ItemStatus;
  trouble: string; answers_gone: string | null; check_place: boolean; gift: { to?: string; message?: string } | null; gifts: GiftCode[];
  questions: Question[]; answers: Answer[]; answers_text: string; files: FileInfo[]; delivered_at: string | null;
}

export interface Order extends Omit<OrderBrief, 'items'> {
  subtotal: number; discount: number; tax: number; tax_name: string; code: string; site: string; payment: string; invoice_url: string;
  completed_at: string | null; items: OrderItem[];
  agreements: Array<{ title: string; body: string; agreed_at: string }>;
  history: Array<{ id: string; words: string; by_name: string; at: string }>;
  sent: Message[];
}

export interface Message { id: string; event: string; status: string; attempts: number; last_error: string; created_at: string; app: string; url: string }

// ---------------------------------------------------------------------------
// Codes

export interface Discount {
  id: string; code: string; kind: 'percent' | 'amount'; value: number; products: string[]; starts_on: string | null; ends_on: string | null;
  max_uses: number; active: boolean; uses: number;
}

export interface GiftCode {
  id: string; code: string; product_id: string; product: string; source: 'bought' | 'owner' | 'test'; recipient: string; note: string;
  expires_on: string; created_at: string; state: 'unused' | 'used' | 'expired' | 'cancelled';
  used_order: { id: string; number: number } | null; bought: { id: string; number: number; email: string } | null;
}

// ---------------------------------------------------------------------------
// Settings, and the side panel

export interface StoreSettings {
  accent: string; logo: string; logo_dark: string; intro: string; support_email: string; notify_email: string; privacy_url: string;
  tax_name: string; tax_rate: number; keep_days: number; users_refund: boolean;
}
export interface StoreView extends StoreSettings { url: string; path: string; logo_picture: Picture | null; logo_dark_picture: Picture | null }

export interface StripeInfo {
  connected: boolean; test_mode: boolean; business: string; webhook_set: boolean; heard_at: string | null; version: string; hosted: boolean;
  can_charge: boolean; events: string[]; webhook_url: string;
}
export interface PayPalInfo { connected: boolean; test_mode: boolean; client_id: string; webhook_set: boolean; heard_at: string | null }

export type AppKind = '' | 'ledger' | 'reports' | 'inbox' | 'members';
export interface Webhook {
  id: string; app: AppKind; url: string; events: string[]; answers: boolean; active: boolean; failed: number; secret?: string;
  last: { event: string; status: string; last_error: string; created_at: string } | null;
}
export interface Site { id: string; origin: string; name: string; has_look: boolean; hears: boolean; updated_at: string }

export interface DashboardInfo {
  figures: { to_do: number; orders_week: number; orders_month: number; taken_month?: number; currency: string };
  attention: Array<{ key: string; text: string; count: number; link: string; level: 'normal' | 'urgent' }>;
  steps: Array<{ key: string; done: boolean }>;
}
