import {
  Activity, ArrowRight, Baby, Blocks, BookOpenText, Bone, Brain, CalendarCheck2, CalendarDays, ChartColumn, ChevronLeft, ChevronRight, CircleHelp, ClipboardCheck,
  ClipboardList, Ear, Ellipsis, Eye, FileText, Flag, Hand, HeartPulse, Hourglass, House, Info, ListChecks, ListTodo, LogOut, Mail,
  MessageCircle, MessagesSquare, Palette, PanelLeftClose, PanelLeftOpen, Phone, PhoneIncoming, RefreshCw, ScrollText, Search, Send,
  Bot, CalendarPlus, CircleCheck, Clock, MailWarning, Smartphone, UserRoundCheck, UserRoundPlus, Stethoscope, UserRound, UserRoundSearch, Venus, X, Droplets, type LucideIcon,
} from "lucide-react";

// Lucide line icons (ISC, docs/licences.md), bundled: nothing is fetched. Always decorative: the text
// next to an icon carries the meaning, so every icon is aria-hidden. Status symbols are NOT here: they
// stay in StatusBadge, HealthBadge and RedFlagBanner (H17-C1).
const ICONS = {
  home: House, calendar: CalendarDays, appointments: CalendarCheck2, chat: MessageCircle, chats: MessagesSquare, phone: Phone,
  hourglass: Hourglass, mail: Mail, flag: Flag, callback: PhoneIncoming, queue: ListTodo, search: Search, sms: Smartphone,
  person: UserRoundSearch, review: ClipboardCheck, triage: ClipboardList, record: BookOpenText, health: Activity,
  chart: ChartColumn, operations: ListChecks, audit: ScrollText, templates: FileText, components: Blocks, theme: Palette,
  collapse: PanelLeftClose, expand: PanelLeftOpen, more: Ellipsis, close: X, help: CircleHelp, signOut: LogOut, send: Send,
  arrow: ArrowRight, refresh: RefreshCw, prev: ChevronLeft, next: ChevronRight,
  info: Info, clock: Clock, bot: Bot, taken: UserRoundCheck, addPerson: UserRoundPlus, addDay: CalendarPlus, done: CircleCheck, blocked: MailWarning,
} satisfies Record<string, LucideIcon>;

const SPECIALTY: Record<string, LucideIcon> = {
  ophthalmology: Eye, gynaecology: Venus, paediatrics: Baby, cardiology: HeartPulse, internal_medicine: Stethoscope,
  dermatology: Hand, endocrinology: Droplets, ent: Ear, general_practice: UserRound, orthopaedics: Bone, psychiatry: Brain,
};

export type IconName = keyof typeof ICONS;

/** `mirror`: the picture points in the reading direction, so it turns round in Urdu. */
export function Icon({ name, size = 20, mirror = false }: { name: IconName; size?: number; mirror?: boolean }) {
  const I = ICONS[name];
  return <I className={mirror ? "icon icon-mirror" : "icon"} size={size} strokeWidth={1.75} aria-hidden="true" focusable="false" />;
}

export function SpecialtyIcon({ code, size = 20 }: { code: string | null | undefined; size?: number }) {
  const I = SPECIALTY[code ?? ""] ?? Stethoscope;
  return <I className="icon" size={size} strokeWidth={1.75} aria-hidden="true" focusable="false" />;
}

/** The clinic mark: a speech bubble (we listen) with a plus (we care). One plain shape. */
export function LogoMark() {
  return (
    <svg className="logo" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true" focusable="false">
      <path className="logo__bubble" d="M11 3h10a8 8 0 0 1 8 8v7a8 8 0 0 1-8 8h-6l-6 4v-4.300A8 8 0 0 1 3 18v-7a8 8 0 0 1 8-8z" />
      <path className="logo__plus" d="M16 9.500v10M11 14.500h10" />
    </svg>
  );
}
