// Third-party marks, unmodified (official geometry and colours, only resized): see web/THIRD_PARTY_NOTICES.md.
// Used only nominatively, next to the brand name, on controls that open that product.

/** Slack mark (octothorpe, 2019). Slack is a trademark and service mark of Slack Technologies, Inc., registered in the U.S. and in other countries. */
export function SlackLogo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 122.8 122.8" className={className} aria-hidden="true" focusable="false">
      <path
        d="M25.8 77.6c0 7.1-5.8 12.9-12.9 12.9S0 84.7 0 77.6s5.8-12.9 12.9-12.9h12.9v12.9zm6.5 0c0-7.1 5.8-12.9 12.9-12.9s12.9 5.8 12.9 12.9v32.3c0 7.1-5.8 12.9-12.9 12.9s-12.9-5.8-12.9-12.9V77.6z"
        fill="#E01E5A"
      />
      <path
        d="M45.2 25.8c-7.1 0-12.9-5.8-12.9-12.9S38.1 0 45.2 0s12.9 5.8 12.9 12.9v12.9H45.2zm0 6.5c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9H12.9C5.8 58.1 0 52.3 0 45.2s5.8-12.9 12.9-12.9h32.3z"
        fill="#36C5F0"
      />
      <path
        d="M97 45.2c0-7.1 5.8-12.9 12.9-12.9s12.9 5.8 12.9 12.9-5.8 12.9-12.9 12.9H97V45.2zm-6.5 0c0 7.1-5.8 12.9-12.9 12.9s-12.9-5.8-12.9-12.9V12.9C64.7 5.8 70.5 0 77.6 0s12.9 5.8 12.9 12.9v32.3z"
        fill="#2EB67D"
      />
      <path
        d="M77.6 97c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9-12.9-5.8-12.9-12.9V97h12.9zm0-6.5c-7.1 0-12.9-5.8-12.9-12.9s5.8-12.9 12.9-12.9h32.3c7.1 0 12.9 5.8 12.9 12.9s-5.8 12.9-12.9 12.9H77.6z"
        fill="#ECB22E"
      />
    </svg>
  );
}

/** Google Chat product icon (2020q4, from Google's product logo set). Google Chat is a trademark of Google LLC. */
export function GoogleChatLogo({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 192 192" className={className} aria-hidden="true" focusable="false">
      <path d="M52,56l0.24,51.95c-0.03,6.65,5.35,12.05,12,12.05H136l4-4l0.24-52c0-6.62-5.36-11.99-11.99-12L56,52.03 L52,56z" fill="#188038" />
      <path d="M54,105.95V54H31.97c-6.6,0.02-11.95,5.37-11.97,11.98v106.48c0,5.35,6.24,8.02,10.02,4.24l24-24.7H126 c6.63,0,12-5.37,12-12v-22H66C59.35,118,53.97,112.6,54,105.95z" fill="#34A853" />
      <path d="M138,118h22c6.63,0,12-5.37,12-12V32c0-6.63-5.37-12-12-12l-94,0c-6.66,0-12.05,5.43-12,12.09V54h72.26 c6.62,0.01,11.74,5.36,11.74,11.99V118z" fill="#5BB974" />
    </svg>
  );
}

/** Elastic mark, single-colour geometry from Simple Icons (CC0 for the drawing; the mark is Elastic's).
 * Elastic and the Elastic logo are trademarks of Elasticsearch B.V., registered in the U.S. and in other countries. */
export function ElasticLogo({ className }: { className?: string }) {
  return (
    // Brand teal on light; on dark #005571 nearly vanishes, so the one-colour mark in the muted tone of the other source icons.
    <svg viewBox="0 0 24 24" className={`text-[#005571] dark:text-muted ${className ?? ""}`} aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M20.345 16.33l-3.959-.926-1.05-2.01 5.177-4.535a3.962 3.962 0 012.559 3.702 4.006 4.006 0 01-2.727 3.77m-2.976 4.68c-.616 0-1.22-.207-1.714-.587l.782-4.077 3.596.841c.115.31.172.642.172.987a2.839 2.839 0 01-2.836 2.836m-2.637-.586a5.92 5.92 0 01-4.908 2.6A5.947 5.947 0 014 15.905l5.167-4.67 5.272 2.403 1.167 2.23zM.928 11.443a4.007 4.007 0 012.726-3.77l3.95.933.927 1.98-5.05 4.565a3.97 3.97 0 01-2.553-3.708m5.703-8.45a2.841 2.841 0 011.723.58l-.789 4.092-3.598-.85a2.842 2.842 0 01-.172-.986A2.84 2.84 0 016.63 2.992m2.66.59A5.92 5.92 0 0120.1 6.93c0 .4-.038.781-.114 1.164l-5.299 4.643-5.251-2.394-1.026-2.19zM24 12.571a4.723 4.723 0 00-3.124-4.454 6.695 6.695 0 00.126-1.29A6.789 6.789 0 0014.22.047 6.769 6.769 0 008.727 2.86a3.586 3.586 0 00-2.204-.754A3.604 3.604 0 003.15 6.959 4.786 4.786 0 000 11.431 4.727 4.727 0 003.139 15.9a6.876 6.876 0 00-.124 1.289 6.773 6.773 0 006.765 6.765c2.19 0 4.22-1.052 5.49-2.824a3.568 3.568 0 002.207.769 3.603 3.603 0 003.374-4.854A4.785 4.785 0 0024 12.572"
      />
    </svg>
  );
}
