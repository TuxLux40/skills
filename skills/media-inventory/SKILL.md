---
name: media-inventory
description: >-
  Use when cataloguing digital purchases (games, ebooks, audiobooks, movies, TV,
  music) into Libib: finding purchases in receipt mail, gathering metadata,
  checking for duplicates and creating entries through the Libib website.
---
# Cataloguing digital purchases in Libib

A generic workflow for keeping Libib collections in step with digital purchases. It assumes digital and physical media are kept in separate collections, one per media kind (e.g. Games (Digital), Books (Digital), Audiobooks (Digital), Movies (Digital), Music (Digital), TV Shows).

## Ground rules
- Write only to the matching digital collection. Never touch physical collections, and never put an item in another kind's collection.
- One entry per item per platform or store. Each entry holds that copy's own price, purchase date and store details, so prices are never summed.
- Enter or correct a Libib entry only when the purchase of that item is proven. Anything uncertain goes on a list for later, instead of being entered.
- Put the price actually paid in Libib's **Price** field. Leave it empty when no receipt exists, and say so in Notes.
- The price is secondary to the entry itself. A proven missing title may be entered even when its individual price is not known, as long as it is certain that doing so does not create a duplicate. Leave the price empty in that case and say in Notes that the individual price is not stated.
- Digital copies have no barcode. Leave EAN/UPC/ISBN barcodes empty unless the digital edition has its own (e.g. an ebook ISBN), and never keep one inherited from a physical edition used as a template.
- **Add-ons:** substantial standalone content (story DLC, a season of a show, a full album bought separately) gets its own entry. Reward unlocks, cosmetic or item packs, bonus tracks and extras become a note on the base item.
- Skip refunded purchases, rentals, subscriptions, hardware, gift cards, wallet top-ups, and store-credit or points redemptions.
- Be consistent: one spelling per platform or format (e.g. `Steam`, `Android`, `Kindle`, `Audible`, `PlayStation 4`) and one form per tag (pick singular or plural and keep to it).

## 1. Find new purchases
1. Search the mailbox for store receipts since the last check, across all folders. Typical senders:
   - Games: Steam, Epic Games Store, GOG, PlayStation Store, Nintendo eShop, Xbox/Microsoft Store, itch.io, Humble, Google Play
   - Ebooks and audiobooks: Amazon Kindle, Audible, Apple Books, Google Play Books, Kobo, Libro.fm, publisher shops
   - Movies, TV and music: Apple TV/iTunes, Google Play/YouTube, Amazon Prime Video purchases (not rentals), Bandcamp, Qobuz, 7digital
2. Search refund mails for the same period ("refund", "Erstattung", "Rückerstattung"). Drop refunded items from the current list, and also match every refund against existing entries in the digital collections: a purchase catalogued on an earlier run and refunded later is flagged for removal (or removed, if the owner has agreed to that), never left silently in the collection.
3. For each item, record the title, store, purchase date, price and currency, media kind, and whether it is a base item, a bundle or an add-on.
4. Watch the price parsing: some receipts write whole amounts as `99,--€`, and decimal commas vary by locale.

## 2. Check for duplicates
1. Export the target collection: Libib Settings → Export Collection Data (CSV). Descriptions span several lines, so parse it with a real CSV parser, not line by line.
2. Match on a normalised title (case-folded, with ™, ®, punctuation and edition suffixes removed), then compare creator or platform (the `creators` column).
3. Watch out for same-name works: remakes and originals, remasters, translations, abridged and unabridged audiobooks, and theatrical and director's cuts. Use the year, edition and narrator to tell them apart.
4. The same work on another platform or store is not a duplicate under the one-entry-per-platform rule. Flag it rather than skipping it silently.

## 3. Gather metadata
Prefer official and structured sources:
- **Games:**
  - Steam: `https://store.steampowered.com/api/appdetails?appids=<APPID>&l=english` returns name, descriptions, developers, publishers, release date and genres. Find the App-ID through the store search or the `/app/<APPID>/` URL, because receipts usually omit it.
  - Others: IGDB (API, needs a free Twitch developer key), MobyGames, PCGamingWiki and the store page itself.
- **Ebooks:** the Open Library API (`https://openlibrary.org/search.json?q=<title>`, `/isbn/<ISBN>.json`), the Google Books API (`https://www.googleapis.com/books/v1/volumes?q=<query>`) and the store page.
- **Audiobooks:** the store page (Audible, Libro.fm) for narrator, length and publisher, and Open Library for the underlying work.
- **Movies and TV:** TMDB (API, free key), IMDb and Wikipedia.
- **Music:** MusicBrainz (API, no key), Discogs and Bandcamp album pages.
- **Tags:** derive them from genres and subjects, then map them onto the collection's existing tag vocabulary instead of inventing new near-duplicates.

Record these per entry: Title, creator or platform (author, narrator, director, artist, or game platform), Studio or Publisher, Release Date, Description, Price, Tags, and Notes such as `<Store> ID <id>; purchased <YYYY-MM-DD> on <Store> for <price>`.

## 4. Create entries in Libib
Libib's REST API covers accounts, managers and patrons only; there is no endpoint for creating items and no import by email. Entries are made through the website or the mobile app:
1. Sign in at libib.com and open **Add Items** (`https://www.libib.com/library/add-item`).
2. Select the target collection and the item type (Book, Movie, Music or Video Game), and check both before every add.
3. **Search tab** first. Accept a result only if it is the same work and edition. Results are often a physical or console edition, so for a digital copy prefer Manual Entry over a wrong-edition template.
4. **Manual Entry** otherwise. Fill the type's fields (title, creators or platform, description, publisher or studio, release date, price) plus Tags, Group and Notes. Leave barcodes empty as above. Libib sets the added date itself.
5. After saving, open the item once to confirm the platform, price and notes stuck, because a note sometimes doesn't save on the first try.
6. For add-on notes, edit the base item and append to its existing Notes, never replace them.

### Bulk alternative: CSV import
Libib provides an import template per type (e.g. `https://support.libib.com/downloads/libib_videogame_import_template.csv`). Rows without a UPC/EAN/ISBN are skipped unless Force Import Mode (paid tier) is on, and how it handles duplicates is not documented. Use CSV import only for a large first load, after a fresh export as a backup.

## 5. Report
List what was added (title, collection, platform, price, how it was created), what was noted on base items, which existing entries were flagged or removed because of a refund, and what was skipped or held back, each with a reason. When nothing new was found, a scheduled check can stay silent.

## Automating it
A weekly scheduled run can do steps 1 to 5. A scheduled run cannot type saved passwords, so if Libib's web session has expired, the run should stop and ask the owner to sign in rather than guess.
