"""사진을 크게 쓰는 배치(에디토리얼 ed·신뢰 리포트 rp 공용): 표지 3종(위 제목+아래 사진·큰 글자만·속마음 인용문),
글 카드 사진 가득(위/아래), 실천·상담 안내 카드의 사진 띠.

어느 카드에 쓸지는 cards/photo_layout.plan이 정하고(ctx.big), 자리가 모자라면 False를 돌려 예전 모양으로 그리게 한다.
시안: info/siman_2026-12-23(저장소 밖)."""
from __future__ import annotations

from typing import List, Optional

from PIL import Image, ImageDraw

from cards import tokens as T
from cards.fonts import display_font, korean_font, text_height, wrap_text_balanced


class BigPhotoMixin:
    """CardNewsRendererService에 섞어 쓴다. 색은 각 레이아웃의 색 묶음(k), 여백(P)·위 띠 높이(top)는 레이아웃이 넘긴다."""

    # --- 조각 ----------------------------------------------------------------
    @staticmethod
    def _big_shade(img: Image.Image, box, color: str, a0: int, a1: int) -> None:
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 <= x0 or y1 <= y0:
            return
        ramp = Image.linear_gradient("L").resize((x1 - x0, y1 - y0)).point([int(a0 + (a1 - a0) * v / 255) for v in range(256)])
        img.paste(Image.new("RGB", (x1 - x0, y1 - y0), color), (x0, y0), ramp)

    def _big_photo(self, img: Image.Image, photo: Image.Image, y0: int, y1: int) -> None:
        img.paste(self._cover_fit(photo, self.WIDTH, int(y1 - y0)), (0, int(y0)))

    def _big_pill(self, draw, text: str, y: int, fill: str, left: Optional[int] = None, right: Optional[int] = None) -> int:
        """배지 하나. 반환: 오른쪽 끝 x."""
        from cards.layout_editorial import on_color
        f = display_font(24, text)
        w = int(f.getlength(text)) + 34
        x = left if left is not None else right - w
        draw.rounded_rectangle([x, y, x + w, y + 46], radius=self._r(6), fill=fill)
        draw.text((x + w / 2, y + 23), text, font=f, fill=on_color(fill), anchor="mm")
        return int(x + w)

    @staticmethod
    def _big_emph(k) -> str:
        """어두운 바탕·사진 위 강조어 색(두 포인트 색 중 밝은 쪽)."""
        from cards.card_renderer import luminance, mix
        g, a = k.get("gold", T.GOLD), k["accent"]
        return mix(g if luminance(g) >= luminance(a) else a, T.WHITE, 0.22)

    def _big_title(self, draw, ctx, k, y: int, start: int, minimum: int, max_h: int, x: int, w: int,
                   light: bool = False, lines: int = 3, bottom: Optional[int] = None) -> int:
        """제목: 낱말·짧은 강조어가 중간에서 끊기지 않고 max_h 안에 들어가는 가장 큰 크기. bottom을 주면 그 위에 맞춰 놓는다."""
        text = ctx.slide.lead_headline or ""
        for term in ctx.emph:
            if len(term) <= 14:
                text = text.replace(term, term.replace(" ", "\u00a0"), 1)
        units = [u.replace("\u00a0", " ") for u in text.replace("\n", " ").split(" ") if u] or [" "]
        if light:
            kw = dict(color=T.WHITE, emph_color=self._big_emph(k))
        else:
            emph, mark = self._emph_style(ctx, k)
            kw = dict(color=k["ink"], emph_color=emph, mark=mark)
        size = max(minimum, int(start * ctx.title_scale))
        while size > minimum:
            f = display_font(size, text)
            if max(f.getlength(u) for u in units) <= w and \
                    self._emph_title(draw, ctx, 0, size, size, lines + 1, x=x, width=w, measure=True, line_gap=1.2, **kw) <= max_h:
                break
            size -= 4
        n = lines + 1                         # 자리가 되면 한 줄 더 써서라도 글자를 자르지 않는다
        if bottom is not None:
            y = bottom - self._emph_title(draw, ctx, 0, size, minimum, n, x=x, width=w, measure=True, line_gap=1.2, **kw)
        return self._emph_title(draw, ctx, int(y), size, minimum, n, x=x, width=w, line_gap=1.2, **kw)

    def _big_lead(self, draw, ctx, k, y: int, x: int, w: int, size: int, light: bool = False, measure: bool = False) -> int:
        """표지의 소개 글(최대 3줄)과 요약 한 줄(최대 2줄). 반환: 끝 y(measure면 높이)."""
        from cards.layout_editorial import _lines
        y0, y = y, y
        lead = " ".join(_lines(ctx.slide.body_content, 4))
        if lead:
            f = korean_font(int(size * ctx.body_scale), "medium")
            all_lines = wrap_text_balanced(lead, f, w)
            if not measure:
                self._clip(lead, len(all_lines) > 3)
            for ln in all_lines[:3]:
                if not measure:
                    draw.text((x, y), ln, font=f, fill=T.IVORY_TEXT if light else k["text"])
                y += int(text_height(f) * 1.46)
        take = (ctx.slide.takeaway or "").strip()
        if take:
            y += 18 if lead else 0
            f, lines = self._fit_lines(take, w - 30, int(size * ctx.takeaway_scale), 26, 2, "bold")
            dot = self._big_emph(k) if light else k["accent"]
            cy = y + int(text_height(f) * 0.55)
            if not measure:
                draw.ellipse([x + 2, cy - 7, x + 16, cy + 7], fill=dot)
            for ln in lines:
                if not measure:
                    draw.text((x + 30, y), ln, font=f, fill=T.WHITE if light else k["ink"])
                y += int(text_height(f) * 1.3)
        return y - y0 if measure else y

    def _big_cover_head(self, img, draw, ctx, k, top: int, P: int, chip: bool = True) -> int:
        """표지 머리줄(에디토리얼): 로고·시리즈 이름·쪽 번호. 리포트는 위 띠에 이미 있어 그리지 않는다. 반환: 다음 y."""
        if ctx.design.layout == "rp":
            return top + 56
        y = top + 44
        x = P
        logo = self._logo_rgba(ctx, 100, plate=True)
        if logo is not None:
            img.paste(logo, (P, y + 25 - logo.height // 2), logo)
            x = P + logo.width + 18
        label = (getattr(ctx.el, "series_label", "") or "").strip() if chip else ""
        if not label and logo is None:        # 로고도 시리즈 이름도 없으면 누구 글인지 알 수 있게 회사 이름
            label = ctx.kit.brand_name or ""
        if label:
            self._big_pill(draw, label, y + 2, k["accent"], left=x)
        self._big_pill(draw, f"{ctx.index + 1:02d} / {ctx.total:02d}", y + 2, k["deep"], right=self.WIDTH - P)
        return y + 50 + 44

    # --- 표지 ----------------------------------------------------------------
    def _big_cover(self, img, ctx, k, photo, top: int, P: int, style: str) -> bool:
        W, H = self.WIDTH, self.HEIGHT
        draw = ImageDraw.Draw(img)
        if style == "split" and photo is None:
            style = "type"                    # 사진이 없으면 큰 글자만
        if style == "split":
            y = self._big_cover_head(img, draw, ctx, k, top, P)
            low = top + int((H - top) * 0.60)                    # 글이 아무리 길어도 사진은 40% 이상
            lead_h = self._big_lead(draw, ctx, k, 0, P, W - 2 * P, 36, measure=True)
            y = self._big_title(draw, ctx, k, y, 112, 52, max(130, low - y - lead_h - 54), P, W - 2 * P)
            y = self._big_lead(draw, ctx, k, y + 18, P, W - 2 * P, 36)
            y = min(max(y + 34, top + int((H - top) * 0.44)), int(H * 0.72))
            self._big_photo(img, photo, y, H)
            return True
        if style == "type":
            from cards.card_renderer import mix
            draw.rectangle([0, top, W, H], fill=k["navy"])
            gold = k.get("gold", k["accent"])
            for r, t in ((400, 0.35), (260, 0.6)):               # 오른쪽 아래 큰 원 — 글자만 있는 면이 심심하지 않게
                draw.ellipse([W - r - 120, H - r - 90, W - 120 + r, H - 90 + r], fill=mix(k["navy"], gold, t * (0.55 if k["dark"] else 1)))
            y = self._big_cover_head(img, draw, ctx, k, top, P) + 50
            foot = H - 62
            lead_h = self._big_lead(draw, ctx, k, 0, P, W - 2 * P, 40, light=True, measure=True)
            y = self._big_title(draw, ctx, k, y, 164, 56, foot - 60 - y - lead_h - 34, P, W - 2 * P, light=True, lines=4)
            self._big_lead(draw, ctx, k, y + 34, P, W - 2 * P, 40, light=True)
            self._big_foot(draw, ctx, k, P, foot)
            return True
        if style == "quote":
            if photo is not None:
                self._big_photo(img, photo, top, H)
                self._big_shade(img, (0, top, W, H), k["deep"], 40, 120)
            else:
                draw.rectangle([0, top, W, H], fill=k["navy"])
            head = self._big_cover_head(img, draw, ctx, k, top, P)
            ix, iw = P + 56, W - 2 * P - 112
            lead_h = self._big_lead(draw, ctx, k, 0, ix, iw, 34, measure=True)
            limit = H - 84 - max(head + 40, top + int((H - top) * 0.30)) - 150 - lead_h - 60
            size_h = self._big_title_height(draw, ctx, k, 86, 48, limit, ix, iw)
            y0 = H - 84 - (150 + size_h + 18 + lead_h + 48)
            draw.rounded_rectangle([P, y0, W - P, H - 84], radius=self._r(18), fill=k["bg"])
            draw.text((ix - 6, y0 + 36), "“", font=display_font(180, "“"), fill=k["accent"])
            y = self._big_title(draw, ctx, k, y0 + 150, 86, 48, limit, ix, iw)
            self._big_lead(draw, ctx, k, y + 18, ix, iw, 34)
            return True
        return False

    def _big_title_height(self, draw, ctx, k, start, minimum, max_h, x, w) -> int:
        probe = ImageDraw.Draw(Image.new("RGB", (4, 4)))
        return self._big_title(probe, ctx, k, 0, start, minimum, max_h, x, w)

    def _big_foot(self, draw, ctx, k, P: int, y: int, nxt: bool = False) -> None:
        """어두운 면·사진 위 바닥 줄: 회사 이름 + 전화(표지) 또는 넘겨 보기."""
        from cards.layout_editorial import _draw_footer_row
        right = T.COPY["next"] if nxt else (f"{T.COPY['phone_prefix']} {ctx.kit.phone}" if ctx.el.show_phone and ctx.kit.phone else "")
        _draw_footer_row(draw, P, self.WIDTH, y, ctx.kit.brand_name or "", right, T.IVORY, T.IVORY if nxt else self._big_emph(k),
                         left_weight="semibold", right_weight="semibold" if nxt else "bold", right_size=28)

    # --- 글 카드 ---------------------------------------------------------------
    def _big_body(self, img, ctx, k, photo, body: List[str], top: int, P: int, para, mode: str, head, footer, foot_top: int, fs: float) -> bool:
        """mode top: 사진이 위 끝까지, 글은 아래. bottom: 글이 위, 사진이 아래 끝까지(요약은 사진 위).
        head(): 머리줄을 그리고 다음 y를 돌려줌(bottom에서만). 사진 자리가 30% 밑이면 False(예전 배치)."""
        from cards.layout_editorial import body_start_size, draw_take_line, take_mode
        from cards.layout_editorial import KICKERS
        W, H = self.WIDTH, self.HEIGHT
        w = W - 2 * P
        probe = ImageDraw.Draw(Image.new("RGB", (4, 4)))
        size = int(body_start_size(body) * ctx.body_scale * fs) if body else 0
        size = min(size, int(40 * ctx.body_scale * fs)) if size else 0
        title_h = self._big_title_height(probe, ctx, k, int(66 * fs), 40, int(230 * fs), P, w)
        body_h = para(probe, body, (P, 0, P + w, int(H * 0.34)), k["text"], size, 28, measure=True) if body else 0
        has_take = take_mode(ctx.slide) != "none"
        if body_h > int(H * 0.34):                                # 글이 너무 길면 예전 배치(글자를 더 줄일 수 있음)
            return False
        draw = ImageDraw.Draw(img)
        page = f"{ctx.index + 1:02d} / {ctx.total:02d}"
        kick = KICKERS.get(ctx.slide.slide_type, "")
        if mode == "top":
            low = foot_top - (92 + 16 if has_take else 0)
            need = 40 + title_h + (20 + body_h if body else 0) + 16
            ph = min(low - need - top, int((H - top) * 0.54))
            if ph < int(H * 0.30):
                return False
            self._big_photo(img, photo, top, top + ph)
            if ctx.design.layout != "rp":
                self._big_shade(img, (0, top, W, top + 170), k["deep"], 110, 0)
                self._big_pill(draw, page, top + 46, k["deep"], right=W - P)
                if kick:
                    self._big_pill(draw, kick, top + 46, k["accent"], left=P)
            y = top + ph + 40 + max(0, (low - top - ph - need) // 3)
            y = self._big_title(draw, ctx, k, y, int(66 * fs), 40, int(230 * fs), P, w)
            if body:
                para(draw, body, (P, y + 20, P + w, low), k["text"], size, 28)
            if has_take:
                draw_take_line(self, draw, ctx, k, (P, foot_top - 92, W - P, foot_top))
            footer()
            return True
        y = head(probe)
        if H - (y + 8 + title_h + (20 + body_h if body else 0) + 34) < int(H * 0.34):
            return False
        y = head(draw)
        y = self._big_title(draw, ctx, k, y + 8, int(66 * fs), 40, int(230 * fs), P, w)
        if body:
            para(draw, body, (P, y + 20, P + w, y + 24 + body_h), k["text"], size, 28)
            y += 20 + body_h
        y += 34
        self._big_photo(img, photo, y, H)
        self._big_shade(img, (0, H - 340, W, H), k["deep"], 0, 238)
        if has_take:
            f, lines = self._fit_lines(ctx.slide.takeaway.strip(), w, int(42 * ctx.takeaway_scale), 28, 2, "bold")
            lh = int(text_height(f) * 1.28)
            ty = H - 118 - lh * len(lines)
            for ln in lines:
                draw.text((P, ty), ln, font=f, fill=T.WHITE)
                ty += lh
        self._big_foot(draw, ctx, k, P, H - 62, nxt=True)
        return True

    # --- 사진 띠(실천·상담 안내) --------------------------------------------------
    def _big_band(self, img, draw, ctx, k, photo, top: int, ph: int, P: int, kick: str, logo: bool = False) -> None:
        """위 사진 띠 + 그 위 제목. ph: 띠 높이."""
        W = self.WIDTH
        self._big_photo(img, photo, top, top + ph)
        self._big_shade(img, (0, top, W, top + ph), k["deep"], 60, 228)
        head = 0
        if ctx.design.layout != "rp":
            head = 110
            x = P
            lg = self._logo_rgba(ctx, 96, plate=True) if logo else None
            if lg is not None:
                img.paste(lg, (P, top + 69 - lg.height // 2), lg)
                x = P + lg.width + 18
            if kick:
                self._big_pill(draw, kick, top + 46, k["accent"], left=x)
            self._big_pill(draw, f"{ctx.index + 1:02d} / {ctx.total:02d}", top + 46, k["deep"], right=W - P)
        self._big_title(draw, ctx, k, 0, 76, 44, ph - head - 44, P, W - 2 * P, light=True, bottom=top + ph - 30)

    def _big_steps(self, img, draw, ctx, k, photo, items: List[str], top: int, P: int, low: int, rows) -> bool:
        """실천·번호 카드: 사진 띠 아래 목록. 항목마다 칸 높이가 모자라면 False."""
        from cards.layout_editorial import KICKERS, split_item_head_desc
        H = self.HEIGHT
        ph = int((H - top) * 0.31)
        room = low - (top + ph + 40)
        each = 190 if any(split_item_head_desc(x)[1] for x in items) else 150
        if not items or len(items) > 4 or room < each * len(items):
            return False
        self._big_band(img, draw, ctx, k, photo, top, ph, P, KICKERS.get(ctx.slide.slide_type, ""))
        rows((P, top + ph + 40, self.WIDTH - P, low))
        return True

    def _big_cta(self, img, draw, ctx, k, photo, top: int, P: int, foot_top: int, radius: int) -> bool:
        """상담 안내: 사진 띠 + 줄인 전화 칸 + 저장 권유 칸. 전화번호가 없거나 넣을 줄이 많으면 False."""
        from cards.layout_editorial import KICKERS, _PHONE_RE, parse_info_rows
        H, W = self.HEIGHT, self.WIDTH
        rows = parse_info_rows(ctx.slide.body_content, 7)
        if not (any(_PHONE_RE.search(v) for _, v in rows) or (ctx.el.show_phone and ctx.kit.phone)):
            return False
        extras = (172 if (ctx.slide.qr_image or "").strip() else 0) + (66 if (ctx.slide.promo_badge or "").strip() else 0)
        # 전화 칸 위 안내 글의 실제 높이(_cta_hero와 같은 글자 크기) — 어림하면 긴 글에서 전화번호가 저장 칸에 가려진다
        lf = korean_font(int(44 * ctx.body_scale * self._ed_fs), "medium")
        hit = next((i for i, (_, v) in enumerate(rows) if _PHONE_RE.search(v)), None)
        leads = [v for i, (lab, v) in enumerate(rows) if not lab and i != hit][:2]
        lead_h = sum(len(wrap_text_balanced(v, lf, W - 2 * P)[:3]) for v in leads) * int(text_height(lf) * 1.46) + (22 if leads else 0)
        labels = sum(1 for lab, v in rows if lab and not _PHONE_RE.search(v))
        need = 30 + lead_h + 280 + labels * 116 + extras + 24 + 118
        ph = min(int((H - top) * 0.44), foot_top - top - need)
        if ph < int((H - top) * 0.24):
            return False
        self._big_band(img, draw, ctx, k, photo, top, ph, P, "" if ctx.kit.logo_path else KICKERS.get("call_to_action", ""), logo=True)
        save_top = foot_top - 118
        ctx.cta_compact = True
        self._cta_hero(img, draw, ctx, k, (P, top + ph + 30, W - P, save_top - 24), radius=radius)
        # 저장 권유 — 사용자가 아래 한 줄을 직접 고쳤으면 그 문구를 쓴다
        own = (ctx.slide.takeaway or "").strip()
        said = "저장" in (ctx.slide.body_content or "")          # 안내 글이 이미 저장을 권하면 같은 말을 두 번 하지 않는다
        text = own if own and (said or own != T.COPY["cta_takeaway"]) else T.COPY["cta_save"]
        draw.rounded_rectangle([P, save_top, W - P, foot_top], radius=radius, fill=k.get("row_panel", k["panel"]), outline=k["line"], width=2)
        bx, by = P + 40, save_top + 32
        draw.polygon([(bx, by), (bx + 38, by), (bx + 38, by + 54), (bx + 19, by + 39), (bx, by + 54)], fill=k["accent"])
        f, lines = self._fit_lines(text, W - 2 * P - 40 - 62 - 30, 36, 26, 2, "bold")
        lh = int(text_height(f) * 1.28)
        ty = save_top + 59 - lh * len(lines) // 2
        for ln in lines:
            draw.text((bx + 62, ty), ln, font=f, fill=k["ink"])
            ty += lh
        return True
