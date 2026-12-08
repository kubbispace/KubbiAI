# Third-Party Notices — KubbiAI Frontend

This directory contains code adapted from open-source projects. Each adapted file notes its origin,
commit, and changes at the top. Complete license texts are included below.

## Paperclip (MIT)

Origin: `paperclip/ui/src`, commit `fb6632530d3d1454f13b6e457cf2752e7489108d`.

Adapted files in `web/src`:

- `components/StatusGlyph.tsx` ← `components/StatusGlyph.tsx`
- `components/GroupHeader.tsx` ← `components/IssueGroupHeader.tsx`
- `components/EmptyState.tsx` ← `components/EmptyState.tsx`
- `components/PropertyRow.tsx` ← `components/issue-properties/primitives.tsx`
- `components/QuotaBar.tsx` ← `components/QuotaBar.tsx`
- `components/CostAmount.tsx` ← `components/CostAmount.tsx`
- `components/KeyboardShortcutsCheatsheet.tsx` ← `components/KeyboardShortcutsCheatsheet.tsx`
- `hooks/useKeyboardShortcuts.ts` ← `hooks/useKeyboardShortcuts.ts`
- `lib/keyboardShortcuts.ts` ← `lib/keyboardShortcuts.ts`
- `pages/org-chart/layout.ts` ← `pages/org-chart/layout.ts` (pack, positions, and column selection; tree edge routing is custom)
- `pages/org-chart/OrgChart.tsx` ← `pages/OrgChart.tsx` (canvas, pan/zoom, touch, and fit-to-screen)
- `components/OrgChartControls.tsx` ← `components/OrgChartControls.tsx`
- `components/LogViewer.tsx` follows the pattern of `components/run-log/LogViewer.tsx` (no code copied).

```
MIT License

Copyright (c) 2025 Paperclip AI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## shadcn/ui (MIT)

The primitives `components/ui/popover.tsx`, `tooltip.tsx`, `tabs.tsx`, and `dropdown-menu.tsx`
follow the shadcn/ui registry over Radix UI, with custom tokens. Popover and DropdownMenu are always
non-modal (modal mode injects `<style>`, which is blocked by the gateway CSP).

```
MIT License

Copyright (c) 2023 shadcn

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Vibe Kanban (Apache License 2.0)

Origin: `vibe-kanban/packages/ui/src/components`, commit `3918b339571d899a84d93dc2889888b96670776f`.
Modified files (each notes its origin and changes at the top):

- `components/RunningDots.tsx` ← `RunningDots.tsx` (keyframes in `src/index.css`)
- `components/StatusDot.tsx` ← `StatusDot.tsx`
- `components/CardListSection.tsx` ← `IssueListSection.tsx`
- `components/CardListRow.tsx` ← `IssueListRow.tsx`
- `pages/card/CardPeek.tsx` (header and Esc) ← `KanbanIssuePanel.tsx`

The full license text follows.

```
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
```

## Third-Party Trademarks (Slack, Google Chat, and Elastic)

`src/components/brand/logos.tsx` embeds third-party marks as SVG components. They are not open-source
code or licensed by this project: they are used strictly nominatively alongside the product name on
buttons or integration cards referencing that product ("Message on Slack", "Message on Google Chat",
"Elastic Security (ELK)"), without altering geometry, proportions, or color (size only) and without
implying sponsorship or endorsement.

- **Slack** — mark (2019 octothorpe) with official colors `#E01E5A`, `#36C5F0`, `#2EB67D`, and
  `#ECB22E`. Guidelines: [Slack Brand Terms](https://slack.com/terms-of-service/slack-brand) and
  [media kit](https://slack.com/media-kit) (do not modify, recolor, or use in place of our brand;
  preserve clear space). Required notice:
  "Slack is a trademark and service mark of Slack Technologies, Inc., registered in the U.S. and in
  other countries."
- **Google Chat** — product icon (`chat_2020q4` from Google's official product logos at
  `fonts.gstatic.com/s/i/productlogos/chat_2020q4/v8/192px.svg`), colors `#188038`, `#34A853`, and
  `#5BB974`. Guidelines: [Google — product co-branding / referring to Google
  APIs](https://partnermarketinghub.withgoogle.com/brands/google/use-cases/product-co-branding/)
  (product icon in context only to indicate the action, e.g., opening Google Chat; full color; no
  alterations other than size; never used as our own mark). "Google Chat is a trademark of Google
  LLC."
- **Elastic** — monochrome mark (`#005571`) drawn from [Simple Icons](https://simpleicons.org)
  (CC0 artwork; trademark owned by Elastic), used only on the "Elastic Security (ELK)" integration
  card alongside the product name. "Elastic and the Elastic logo are trademarks of Elasticsearch
  B.V., registered in the U.S. and in other countries." Review the
  [Elastic trademark guidelines](https://www.elastic.co/legal/trademarks) before redistribution.
- **CrowdStrike** — no embedded mark: no redistributable vector mark is included. The card uses a
  generic Lucide (ISC) icon alongside the product name.

Links: the Slack button uses the documented deep link `slack://user?team=<T>&id=<U>`
([docs.slack.dev — deep linking](https://docs.slack.dev/interactivity/deep-linking/)); the fallback
opens the workspace web client (`https://app.slack.com/client/<T>`). Google does not document a
direct-message link by email (only the `spaces.findDirectMessage` API), so the button opens
`https://chat.google.com` and copies the email address.

## affaan-m/ecc (MIT)

Origin: `https://github.com/affaan-m/ecc`, version `2.2.3`, commit `4adeee6`.

The curated catalog of skills in `src/kubbiai/platform/knowledge/catalog/` (guardrails, verification,
agent hardening, security review, static MCP review, OWASP perimeter audit, TDD, code review,
prior research, ADRs, REST API, PostgreSQL, Docker, approval contract, and agent evaluation) was
adapted from ECC skills and common rules, keeping upstream attribution in each file.

```
MIT License

Copyright (c) 2026 Affaan Mustafa

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## npm Dependencies

All dependencies use permissive licenses; exact versions are recorded in `package.json` and
`package-lock.json`.

| Package | License |
| --- | --- |
| react, react-dom, react-router-dom, @tanstack/react-query, cmdk, @radix-ui/react-popover, @radix-ui/react-tooltip, @radix-ui/react-tabs, @radix-ui/react-dropdown-menu, clsx, tailwind-merge, lucide-react (ISC), marked | MIT / ISC |
| @dnd-kit/core, @dnd-kit/sortable, @dnd-kit/utilities, @dnd-kit/accessibility (board and backlog drag-and-drop; does not inject `<style>`) | MIT |
| tslib (@dnd-kit dependency) | 0BSD |
| dompurify | MPL-2.0 or Apache-2.0 |
| @fontsource/nunito-sans, @fontsource/jetbrains-mono | SIL Open Font License 1.1 |
| tailwindcss, @tailwindcss/vite, vite, @vitejs/plugin-react, typescript | MIT / Apache-2.0 (build) |
| vitest 5.1.0, @testing-library/react 16.3.3, @testing-library/dom 10.4.2, @testing-library/user-event 14.6.12, jsdom 31.0.1 (tests only: `npm --prefix web test`; excluded from bundle) | MIT |
