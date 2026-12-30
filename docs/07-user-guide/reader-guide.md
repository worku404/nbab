# Reader guide

**Audience:** readers using the Nebab website. For the native Android app's reader, offline downloads, and local progress behavior, see the [Flutter user guide](../08-flutter/user-guide.md).

## Browse and open books

1. Open the home page to see featured/recommended titles, or choose **Books** to browse the catalog.
2. Select a cover/title to open the overview. The overview shows available languages, chapter list, reading estimates, and saved progress when signed in.
3. Choose **Start Reading**. Public books can be read without signing in. A signed-in reader may see **Continue** to return to their last-read chapter.
4. Use the chapter list or previous/next controls to navigate. On long readers, chapters are also loaded as you scroll.

## Language and appearance

- Switch the interface/content language with the reader language control. A language is only available if that book has content in it; unavailable translations are shown rather than silently replaced.
- Reader appearance, theme, and text-size options are available in the reader controls. Preferences may be stored in the browser.
- The UI language is also influenced by `?lang=en`/`?lang=am` or the site's language cookie; Amharic is the default.

## Create an account and save progress

1. Use the account/login control and choose registration or login.
2. Registration requires a username and password. The site remembers the account with a signed session cookie; the configured session lifetime is 30 days.
3. While signed in, enrollment, last-read chapter, and completed chapter count can be saved. Book likes are available from book pages.
4. The reader marks a chapter complete when you reach the end of a chapter with content. Guest progress is not saved to an account.
5. Use the account control to log out. Book reading remains available for public books.

Book likes require login. If the database is temporarily unavailable, these account-backed features may be disabled while public content remains readable.

## Audio and sharing

- Use the chapter audio control when audio is available. Audio is pre-generated; some chapters/languages may not have a cache file yet.
- The background soundtrack is optional and depends on the site's configured local or remote audio asset.
- Use the share control to share the current book/chapter where the browser supports Web Share; otherwise the reader can copy the link.

## Privacy and access

Public catalog books can be viewed without an account. Database-backed drafts and pending/rejected books are private to their owner and site administrators. Do not share private book/job links with people who should not see that content.

For the PDF contribution workflow, see [PDF upload and drafts](pdf-upload-and-drafts.md).
