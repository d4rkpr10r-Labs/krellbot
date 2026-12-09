/**
 * The way back to a connected session, in words that hold however Krellbot
 * runs. The archive's launcher runs it in a terminal or console window and
 * opens the browser, and INSTALL.txt stops it with Ctrl+C in that window. A
 * Krellbot reached through a tunnel (deploy/docker) runs elsewhere and opens
 * no browser. Both print "Workstation running at <address>". So these words
 * never say "on this computer" and never promise a new tab.
 *
 * Quitting comes first: a second Krellbot started on the same home while the
 * first still runs rewrites the first one's research jobs as interrupted on
 * disk (`JobManager._restore_jobs`), and the two keep separate sessions.
 */
const HOW_TO_QUIT = "press Ctrl+C in the window where it is running, or close that window";
const START_AGAIN = "Then start Krellbot again and use the page it opens or the address it prints.";

/** Krellbot answers, so it is running: it is quit before it is started again. */
export const QUIT_THEN_START_AGAIN = `Quit Krellbot first: ${HOW_TO_QUIT}. ${START_AGAIN}`;

/** Krellbot does not answer: it may have been closed, or be open but hung. */
export const IF_OPEN_QUIT_THEN_START_AGAIN = `If it is still open, quit it first: ${HOW_TO_QUIT}. ${START_AGAIN}`;
