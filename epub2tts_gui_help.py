"""The GUI's Help window (F1)."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

HELP_CSS = """
h1 { font-size: 18pt; margin-bottom: 2px; }
h2 { font-size: 14pt; margin-top: 18px; border-bottom: 1px solid #999; }
h3 { font-size: 11pt; margin-top: 12px; }
code, pre { font-family: Consolas, monospace; }
pre { background: #f2f2f2; color: #222; padding: 6px; }
td, th { padding: 2px 8px; vertical-align: top; }
th { text-align: left; }
.tip { color: #555; }
a { color: #1a5fb4; }
"""

HELP_HTML = """
<h1>epub2tts-kokoro</h1>
<p>Turns EPUBs, web articles, text and Markdown files into audiobooks with the
<a href="https://huggingface.co/hexgrad/Kokoro-82M">Kokoro-82M</a> text-to-speech model,
running locally on your own computer, or with Microsoft Edge's online voices. Press <b>F1</b> to
open this window at any time.</p>

<p><b>Contents:</b>
<a href="#quick">Quick start</a> ·
<a href="#window">The window</a> ·
<a href="#epub">EPUBs</a> ·
<a href="#web">Web articles</a> ·
<a href="#text">Text and Markdown</a> ·
<a href="#settings">Conversion settings</a> ·
<a href="#sandbox">Sandbox</a> ·
<a href="#dictionary">Pronunciation dictionary</a> ·
<a href="#cleanup">Automatic text clean-up</a> ·
<a href="#tips">Tips and troubleshooting</a> ·
<a href="#tech">How it works (technical)</a></p>

<h2 id="quick"><a name="quick"></a>Quick start</h2>
<ol>
<li>In <b>Settings</b>, set the <b>Inputs Dir</b> (where your books' text goes) and the
<b>Outputs Dir</b> (where audio is written). The <b>ONNX Model</b> and <b>Voices File</b>
default to <code>models/kokoro-v1.0.onnx</code> and <code>models/voices-v1.0.bin</code>.</li>
<li><b>Drag and drop an EPUB anywhere onto the window</b> (or click <b>Extract EPUB…</b> in
the Inputs tab). Accept or change the folder name, which defaults to
<i>Book Title - Author</i>, and click <b>Extract</b>.</li>
<li>Open the new folder in the <b>Inputs</b> tab. Delete chapter files you don't want read
(cover page, table of contents, copyright, index, bibliography…) and fix anything odd.</li>
<li>Try a voice and speed in the <b>Sandbox</b> tab.</li>
<li>Select the book folder in the <b>Inputs</b> tab and click <b>Convert Selected</b>.
It's added to the <b>Queue</b> tab, which shows its progress (details in the <b>Console</b>); the
finished audiobook appears in the <b>Outputs</b> tab.</li>
</ol>

<h2 id="window"><a name="window"></a>The window</h2>
<table>
<tr><th>Settings</th><td>Folders, model files and the optional pronunciation dictionaries:
click <b>Dictionaries</b> to tick the ones to use, from the <code>.txt</code> files in the
<b>Dictionaries Dir</b>, and put them in order (see <a href="#several">Using several
dictionaries</a>). Everything you change is saved automatically to <code>epub2tts_gui_settings.json</code>
next to the program.</td></tr>
<tr><th>Conversion</th><td>Voice, speed, pauses and output format, used by both
<b>Convert Selected</b> and the Sandbox. <b>Stop</b> stops after the current paragraph.</td></tr>
<tr><th>Inputs tab</th><td>Your Inputs Dir. Shows <code>.txt</code>, <code>.md</code> and
<code>.epub</code> files and folders. Select one or more files or book folders (Ctrl/Shift-click)
and click <b>Convert Selected</b>. Double-click an EPUB to extract it, or a text file to open it
in your editor. Right-click for more, including <b>Delete…</b> for files and folders.</td></tr>
<tr><th>Outputs tab</th><td>Your Outputs Dir. Double-click to play; right-click to reveal in
Explorer or delete files and folders.</td></tr>
<tr><th>Dictionaries tab</th><td>Your pronunciation dictionaries: create and edit them, and build
entries by ear; right-click one to delete it. See <a href="#dictionary">Pronunciation
dictionary</a>.</td></tr>
<tr><th>Deleting</th><td><b>Delete…</b> in the Inputs, Outputs and Dictionaries right-click
menus moves things to the Recycle Bin, after asking, so they can be restored. Select several
items (Ctrl/Shift-click) and right-click one of them to delete them all.</td></tr>
<tr><th>Queue tab</th><td>Conversions waiting, running and finished. See
<a href="#queue">Queue</a>.</td></tr>
<tr><th>Sandbox tab</th><td>Speak a short text with the current settings. See
<a href="#sandbox">Sandbox</a>.</td></tr>
<tr><th>Console</th><td>Everything the program prints: progress, speed, warnings and errors.</td></tr>
<tr><th>Theme</th><td>Next to Help: Light, Dark, or System to follow Windows.</td></tr>
</table>
<p>You can drop things anywhere on the window: EPUBs are extracted, web links and saved
<code>.html</code> pages become web articles, and <code>.txt</code>/<code>.md</code> files or book
folders are added to the Queue.</p>
<p class="tip">Hover over any control for a short explanation.</p>

<h2 id="epub"><a name="epub"></a>EPUBs</h2>
<p>An EPUB is converted in two steps, so you can tidy the text before spending time on audio:</p>
<ol>
<li><b>Extract</b>: drag and drop one or more EPUBs onto the window, use <b>Extract EPUB…</b>,
or double-click an EPUB in the Inputs tab. This creates a folder in your Inputs Dir with:
<ul>
<li>one <code>NN Title.txt</code> file per chapter, in reading order, starting with a
<code># Title</code> line</li>
<li><code>cover.png</code>, embedded as the audiobook's cover art</li>
<li><code>book.json</code>, holding the book's title and author for the audio file's tags</li>
</ul></li>
<li><b>Convert</b> the folder (see below).</li>
</ol>
<p>Between the two steps, you can freely:</p>
<ul>
<li><b>delete</b> chapter files you don't want read (front matter, footnote pages, notes,
bibliography, index)</li>
<li><b>rename</b> files to reorder them: files are read in natural number order
(<code>2</code> before <code>10</code>)</li>
<li><b>edit</b> the text, including the <code># Title</code> line, which becomes the chapter
name (and is read aloud if <i>Read chapter titles</i> is on)</li>
<li>edit <code>book.json</code> or replace <code>cover.png</code></li>
</ul>
<p>The EPUB must be DRM-free. Chapter titles come from the chapter's headings, then its
table-of-contents entry, then a short ALL-CAPS first line; failing all of those you'll see an
internal name like <code>Id160</code>, which you can rename.</p>

<h2 id="web"><a name="web"></a>Web articles</h2>
<p>Click <b>Add Web Article…</b> in the Inputs tab (or press <b>Ctrl+L</b>; a link on the
clipboard is filled in for you), or drag links from your browser onto the window. Several
links dropped at once are fetched one after another.</p>
<ul>
<li>Only the article is kept: menus, ads, comments, sign-up boxes, captions and trailing
reference lists are dropped. Subheadings are read as short paragraphs, so an article is one
chapter.</li>
<li>A window shows what was found. Fix the title, author or site, and delete anything that
shouldn't be read. <b>Save</b> writes
<code>Inputs\\Web\\&lt;site&gt;\\&lt;date&gt; &lt;title&gt;.md</code> (plus the page's preview
image as its cover); <b>Save &amp; Convert</b> also converts it straight away.</li>
<li>Pages that block downloads, need a login or are built by JavaScript can't be fetched
directly. Open them in your browser, save them with <b>Ctrl+S</b> (<i>Web Page, HTML only</i>)
and drop the <code>.html</code> file onto the window instead.</li>
</ul>

<h2 id="text"><a name="text"></a>Text and Markdown files</h2>
<p>Any <code>.txt</code> or <code>.md</code> file can be converted, not just extracted EPUBs:</p>
<ul>
<li><b>A single file</b> becomes one audiobook. <code>#</code> headings (any level) start new
chapters; text before the first heading is a chapter named after the file.</li>
<li><b>A folder</b> of files becomes one audiobook, with the files read in name order.
Each file can contain one or more chapters.</li>
<li>Optional first lines <code>Title: …</code> and <code>Author: …</code> set the audio
file's tags (a folder's <code>book.json</code> takes priority).</li>
<li>For a single file, a <code>.png</code>/<code>.jpg</code> with the same name next to it is
used as the cover; for a folder, <code>cover.png</code> or <code>cover.jpg</code> inside it.</li>
<li>Blank lines separate paragraphs. Markdown formatting (bold, links, images, lists, quotes,
tables) is stripped, and code blocks are skipped.</li>
</ul>

<h2 id="settings"><a name="settings"></a>Conversion settings</h2>
<table>
<tr><th>Preset</th><td>A saved set of the engine, model files, provider, voice and blend,
language, Edge pitch, speed, the four pauses, Trim silence and Read chapter titles. Set them up,
click <b>Save…</b> and give it a name (e.g. <i>Dawkins narration</i>); pick it from the list later
to bring them all back. <i>(modified)</i> means something changed since; <b>Save…</b> with the same
name updates the preset. The dictionary, output format and folders aren't part of a preset.</td></tr>
<tr><th>Engine</th><td><b>Kokoro (ONNX Runtime)</b>: runs on this computer, the default.<br>
<b>Kokoro (PyTorch)</b>: the same voices through PyTorch; slower on CPU, but can use a GPU.<br>
<b>Microsoft Edge (online)</b>: Microsoft's neural voices, 300+ of them in over 70 languages,
free and fast but sent over the internet, so it needs a connection. Pick a language, then a
voice; <b>Pitch</b> raises or lowers it. Blending, the sentence/clause pauses and phoneme
dictionary entries don't apply (respellings do).</td></tr>
<tr><th>Voice</th><td>Kokoro voice names start with a language letter and a gender letter:
<code>a</code> American English, <code>b</code> British English, <code>e</code> Spanish,
<code>f</code> French, <code>h</code> Hindi, <code>i</code> Italian, <code>j</code> Japanese,
<code>p</code> Brazilian Portuguese, <code>z</code> Mandarin; then <code>f</code> female or
<code>m</code> male. So <code>bf_emma</code> is a British English female voice. English voices
are by far the best; <code>af_heart</code> and <code>af_bella</code> are good starting points.</td></tr>
<tr><th>▶ (preview)</th><td>Speaks a sentence or two (the start of the Sandbox text) with the
current settings and plays it in the program. Previews are kept, so replaying one is instant.</td></tr>
<tr><th>Blend with</th><td>Mixes a second voice into the first, by the percentage given, to
create a new voice.</td></tr>
<tr><th>Language</th><td>How text is turned into sounds. <i>Auto</i> uses the voice's
language. Choosing British English with an American voice gives a British accent, for example.</td></tr>
<tr><th>Speed</th><td>0.5× to 2.0×; 1.0 is natural.</td></tr>
<tr><th>Sentence / clause pause</th><td>Extra silence after <code>. ! ?</code> and after
<code>, ; :</code> (ONNX engine only).</td></tr>
<tr><th>Paragraph / chapter pause</th><td>Silence after each paragraph and at the end of
each chapter.</td></tr>
<tr><th>Output</th><td><b>M4B audiobook</b>: one file with chapter markers, best for
audiobook players.<br><b>One .m4a per chapter</b>: a folder of numbered tracks.<br>
<b>Single .m4a</b>: one file without chapter markers.<br>
Files are named <code>&lt;book&gt; (&lt;voice&gt;)</code>; an existing file with the same name is
replaced.<br>
Subfolders of the Inputs Dir are mirrored in the Outputs Dir. If you convert chapter files
from a book folder one at a time, each goes into the same <code>Outputs/&lt;book folder&gt;/</code>
(per-chapter mode writes <code>NN Title.m4a</code> straight into it), tagged with the book's
title, author, cover and track number.</td></tr>
<tr><th>Bitrate</th><td>AAC quality. The model produces 24 kHz mono, so 64k–96k is already
plenty; 128k is the safe default.</td></tr>
<tr><th>Provider</th><td>The ONNX Runtime backend. <i>Default</i> (CPU) works everywhere.
GPU providers appear here only if a GPU build of ONNX Runtime is installed
(for example <code>onnxruntime-directml</code> or <code>onnxruntime-gpu</code>).</td></tr>
<tr><th>Phonemizer</th><td>How English text is turned into sounds before Kokoro reads it.
<i>Misaki</i> (the default) is what Kokoro was trained with: it knows words with two
pronunciations (read/read, lead/lead), says numbers and abbreviations well, and writes sounds the
way the model learned them. <i>espeak</i> is what this engine used before; pick it to compare,
or if a book sounds better with it. Other languages always use espeak. Changing it re-renders
chapters you've already converted.</td></tr>
<tr><th>Read chapter titles</th><td>Speak each chapter's title before its text.</td></tr>
<tr><th>Trim silence</th><td>Trims the model's own silence where long sentences are split up.
Usually best left on.</td></tr>
</table>
<h3 id="queue"><a name="queue"></a>Queue</h3>
<p><b>Convert Selected</b> adds the selected files and folders to the <b>Queue</b> tab and starts
it; you can keep adding while it runs, including web articles with <b>Save &amp; Convert</b>.</p>
<ul>
<li>Each job keeps the Conversion settings it was added with, so you can queue a book, change the
voice, and queue it again. The same book with the same settings isn't added twice.</li>
<li>Jobs run top to bottom. Use ▲/▼ to reorder, <b>Remove</b> (or Del) to take waiting jobs off,
<b>Retry</b> to convert a finished or failed job again, and <b>Clear Finished</b> to tidy up.
Hover over a failed job's status for the reason.</li>
<li>Double-click a finished job to play it; right-click to reveal its output or source.</li>
<li>The queue is saved in <code>epub2tts_gui_queue.json</code>. Jobs still waiting when you close
the program are there next time: click <b>Start</b> to carry on.</li>
</ul>
<h3>Stopping and resuming</h3>
<p><b>Stop</b> finishes the current paragraph and stops the queue; the job goes back to waiting.
Finished chapters are kept, so <b>Start</b> (or converting the same book again with the same
settings) resumes where it left off. Changing a
chapter's text, the voice, the speed, the pauses or the dictionary re-renders the affected
chapters. Rendered chapters are kept in <code>%TEMP%\\epub2tts-kokoro-work</code> until the
book has been encoded.</p>

<h2 id="sandbox"><a name="sandbox"></a>Sandbox</h2>
<p>Type or paste some text and click <b>▶ Play</b> to hear it with the current Conversion
settings, or <b>Convert Sample</b> to save it as a file: a quick way to compare voices, speeds
and pauses, or to test a dictionary entry.</p>
<ul>
<li><b>▶ Play</b> speaks the whole text inside the program without saving anything. Playing the
same text with the same settings again is instant.</li>
<li>While a sample is being made or played, a <b>■ Stop</b> button appears next to Convert Sample.
It stops making the sample after the current paragraph (nothing is saved or played) and stops
playback.</li>
<li>Samples go to <code>&lt;Outputs Dir&gt;\\samples</code> unless you choose another folder
in <b>Save to</b>.</li>
<li>File names describe the settings, so samples are easy to compare: for example
<code>us_adam_spd95_sp25s_cp10s.wav</code> is American Adam at 0.95× speed with a 0.25 s
sentence pause and a 0.10 s clause pause. A name that already exists gets
<code>_2</code>, <code>_3</code>… added.</li>
<li><b>Format</b>: <code>wav</code> (lossless), <code>mp3</code> or <code>m4a</code>.
Tick <b>Play when done</b> to hear it straight away, inside the program.</li>
<li><b>Show Phonemes</b> prints the sounds the engine would speak to the Console, without making
audio. Use it to write dictionary entries.</li>
</ul>

<h2 id="dictionary"><a name="dictionary"></a>Pronunciation dictionary</h2>
<p>For names, scientific and foreign words the engine mispronounces, a dictionary tells it how to
say them. It's a plain text file (UTF-8), with one entry per line:</p>
<pre>
# Anything after a # is a comment
Archaeopteryx = /ˌɑɹkiˈɑptəɹɪks/    # exact phonemes
Tiktaalik = /tɪkˈtɑlɪk/
Nguyen = win                        # sounds-like respelling
Hermione = her my oh nee
</pre>
<ul>
<li><b><code>word = /phonemes/</code></b> gives the exact sounds, between slashes.</li>
<li><b><code>word = respelling</code></b> replaces the word with text that sounds right.
This is often easiest, and works with every voice and language.</li>
<li>Matching is case-insensitive and whole-word only (<code>cat</code> won't change
<i>category</i>). Entries can be phrases (<code>New Caledonia = …</code>), and longer entries
win over shorter ones.</li>
<li>Lines without an <code>=</code> (other than blank and comment lines) are an error, shown in
the Console.</li>
<li>The dictionary sees the text after the <a href="#cleanup">automatic clean-up</a>, so
<code>Mr.</code> is already <code>Mister</code>, for example.</li>
</ul>
<h3>Making a dictionary</h3>
<p>Everything is in the <b>Dictionaries</b> tab:</p>
<ol>
<li>Set the <b>Dictionaries Dir</b> in Settings to a folder for your dictionaries. The tab lists
every <code>.txt</code> file in it; ✓ marks the ones used for conversions, numbered in their
order of priority (chosen with <b>Dictionaries</b> in Settings, or right-click → <b>Use for
Conversions</b> / <b>Stop Using</b>). Double-click a
file, or right-click → <b>Open</b>, to open it in your text editor.</li>
<li>Click <b>New…</b> to create a dictionary, e.g. one per book or subject such as
<code>dawkins</code>, or copy <code>dictionary.example.txt</code> from the program folder into the
Dictionaries Dir.</li>
<li>Under <b>Build an entry</b>, type the <b>Word</b> as it's written and how it <b>Sounds
like</b>, for example <code>fanner uh ZOH ik</code>. Put the stressed part in CAPITALS.
The <b>Entry</b> line shows what will go in the dictionary.</li>
<li>Optionally type a <b>Test with</b> sentence that uses the word: words sound different in
context than on their own.</li>
<li>Click <b>▶ Before</b> to hear how it's said now and <b>▶ After</b> to hear it with the
entry. The Console shows the phonemes of each.</li>
<li>If a respelling can't get it right, click <b>Get Phonemes</b>. It turns the respelling (or
the word itself, if Sounds like is empty) into exact phonemes, which you can then edit in the
Entry line: change a symbol using the table below, or move the stress mark <code>ˈ</code> to just
before the stressed vowel. ▶ After again to check.</li>
<li>Click <b>Add to Dictionary</b> to add it to the dictionary selected in the list (it asks
before replacing an existing entry for the word), or <b>Copy</b> to paste it in yourself.</li>
</ol>
<h3>Checking a word list</h3>
<p>To go through many words at once, click <b>New from Word List…</b> (makes a new dictionary) or
<b>Add Words…</b> (adds to the dictionary selected in the list).</p>
<ol>
<li>Paste the words, one per line or separated by commas, or click <b>Load File…</b> (another
dictionary works too: its words are used). Add Words can leave out words the dictionary already
has.</li>
<li>Click <b>Start</b>. Each word is shown, and played unless you untick <b>Play each word as it
comes up</b>; <b>▶ Play</b> plays it again.</li>
<li>If it sounds right, click <b>Skip</b> (Alt+S): it stays out of the dictionary.</li>
<li>If not, type how it should sound in <b>Sounds like</b> (stressed part in CAPITALS) and press
Enter to hear it; or use <b>Get Phonemes</b> and edit the Entry line. When it's right, click
<b>✓ Accept</b> (Alt+A): it's saved to the dictionary straight away and the next word comes up.</li>
<li><b>◀ Back</b> returns to the previous word, and <b>Done</b> stops; everything accepted is
already saved. A new dictionary is only created once you accept a word.</li>
</ol>
<h3>Editing a dictionary</h3>
<p>Select a dictionary and click <b>Edit</b> (or right-click → <b>Edit…</b>) to go through its
entries in the same window. Each entry plays as it comes up, using what's in the dictionary.</p>
<ul>
<li><b>▶ Play Entry</b> plays the entry as shown; <b>▶ Without Entry</b> plays the word with no
dictionary, for comparison.</li>
<li>To change an entry, type a new <b>Sounds like</b>, edit the phonemes in the <b>Entry</b> line,
or use <b>Get Phonemes</b>. Clearing Sounds like brings the current entry back.</li>
<li><b>✓ Accept</b> saves the change straight away; comments on the line are kept. <b>Skip</b> leaves
the entry as it is, undoing anything you typed. <b>Done</b> stops part-way.</li>
<li><b>Remove</b> takes the word out of the dictionary straight away, along with any comment on its
line. If you change your mind, <b>◀ Back</b> to it and <b>✓ Accept</b> puts it back, at the end of
the file and without the comment.</li>
</ul>
<p>Dictionary files are re-read every time, so there's no need to reload one after editing it.
<b>Show Phonemes</b> in the Sandbox also prints the phonemes for a whole passage.</p>
<h3 id="several"><a name="several"></a>Using several dictionaries</h3>
<p>Click <b>Dictionaries</b> in Settings to choose which dictionaries a conversion uses. Tick
them, then put them in order, most important first: drag them, or use <b>Move Up</b> and
<b>Move Down</b>. If a word is in more than one, the entry in the one nearest the top is used,
so a book's own dictionary can go above a general one and override it. <b>Use None</b> converts
without a dictionary. The Console says how many words were in more than one.</p>
<p>A new dictionary is used straight away if none was in use. Right-click → <b>Use for
Conversions</b> adds a dictionary at the bottom of the order, and <b>Stop Using</b> takes it out.
Samples made with a dictionary get <code>_dict</code> in their names.</p>
<h3>Phoneme symbols</h3>
<p>Kokoro uses IPA. The most useful symbols:</p>
<table>
<tr><td><code>ˈ</code> main stress</td><td><code>ˌ</code> secondary stress</td>
<td>(put before the stressed syllable's vowel)</td></tr>
<tr><td><code>æ</code> c<b>a</b>t</td><td><code>ɑ</code> f<b>a</b>ther</td><td><code>ɛ</code> b<b>e</b>d</td></tr>
<tr><td><code>ɪ</code> s<b>i</b>t</td><td><code>i</code> s<b>ee</b></td><td><code>ʌ</code> c<b>u</b>p</td></tr>
<tr><td><code>ʊ</code> b<b>oo</b>k</td><td><code>u</code> f<b>oo</b>d</td><td><code>ə</code> <b>a</b>bout</td></tr>
<tr><td><code>ɔ</code> th<b>ou</b>ght</td><td><code>ɜ</code> b<b>i</b>rd</td><td><code>ɚ</code> butt<b>er</b> (US)</td></tr>
<tr><td><code>eɪ</code> d<b>ay</b></td><td><code>aɪ</code> m<b>y</b></td><td><code>oʊ</code> g<b>o</b></td></tr>
<tr><td><code>aʊ</code> n<b>ow</b></td><td><code>ɔɪ</code> b<b>oy</b></td><td><code>ɹ</code> <b>r</b>ed</td></tr>
<tr><td><code>θ</code> <b>th</b>in</td><td><code>ð</code> <b>th</b>is</td><td><code>ʃ</code> <b>sh</b>e</td></tr>
<tr><td><code>ʒ</code> vi<b>s</b>ion</td><td><code>tʃ</code> <b>ch</b>ip</td><td><code>dʒ</code> <b>j</b>am</td></tr>
<tr><td><code>ŋ</code> si<b>ng</b></td><td><code>j</code> <b>y</b>es</td><td><code>ɡ</code> <b>g</b>o</td></tr>
</table>
<p class="tip">Copying from Show Phonemes is the surest way to get symbols the model knows. If an
entry uses a symbol it doesn't know, the Console warns you and that symbol is skipped. Two common
keyboard lookalikes are fixed for you: a plain <code>g</code> becomes <code>ɡ</code>, and an
apostrophe <code>'</code> becomes the stress mark <code>ˈ</code>. You can write standard IPA, as
dictionaries and Gemini do; it's converted to the form the model learned. Stress marks are moved
to just before their vowel: most dictionaries write Goldbach as <code>/ˈɡoʊldbɑːx/</code>, which
the model would read as "a-Goldbach", so it's read as <code>/ɡˈoʊldbɑːx/</code>. For English, an
<code>r</code> becomes <code>ɹ</code> (the model's <code>r</code> is a rolled r), and syllable
dots (<code>ɡoʊld.bɑːx</code>) and tie bars (<code>t͡ʃ</code>) are dropped.</p>

<h2 id="cleanup"><a name="cleanup"></a>Automatic text clean-up</h2>
<p>Book text is full of things that read badly aloud. When an EPUB is extracted, the text is
rewritten for speech, so you can see (and change) the result in the <code>.txt</code> files. The
same clean-up runs again on every <code>.txt</code>/<code>.md</code> you convert, so your own
files benefit too. It is designed for English.</p>
<table>
<tr><th>Removed</th><td>footnote markers (<code>constants.*</code>, <code>†</code>, superscript
digits), numbered citations (<code>[284]</code>), bullets at the start of footnotes
(<code>· This idea…</code>), leftover HTML/Markdown, soft hyphens, and the
<code>http://</code>/<code>www.</code> part of web addresses</td></tr>
<tr><th>Spelled out</th><td><code>π</code> pi, <code>70°C</code> 70 degrees Celsius,
<code>10²</code> 10 squared, <code>10⁶</code> 10 to the power of 6, <code>7 μm</code>
7 micrometres, <code>±</code> <code>≈</code> <code>×</code> <code>½</code> and others</td></tr>
<tr><th>Abbreviations</th><td>Mr., Mrs., Dr., Prof., St. (before a name), e.g., i.e., etc.,
et al., vs., and c., p., pp., No., Fig. before a number</td></tr>
<tr><th>Numbers</th><td>ranges (<code>12-15</code> → 12 to 15) and Roman numerals after
Chapter/Part/Book/Act (<code>Chapter XIV</code> → Chapter 14). Years, decimals, money and times
(<code>1859</code>, <code>the 1990s</code>, <code>3.14</code>, <code>$5.99</code>,
<code>10:30</code>) are spoken properly but left as they are in the files.</td></tr>
<tr><th>Cladograms</th><td><code>{{humans + {chimpanzees + bonobos}} + gorillas}</code> →
humans, plus chimpanzees and bonobos, plus gorillas</td></tr>
<tr><th>Titles</th><td>ALL-CAPS titles are title-cased; a title-only page is merged into
the next chapter</td></tr>
</table>
<p class="tip">Sentences with three or more ALL-CAPS words in a row are read in lower case, so
they aren't spelled out letter by letter.</p>

<h2 id="tips"><a name="tips"></a>Tips and troubleshooting</h2>
<ul>
<li><b>Speed.</b> On a typical laptop CPU, expect roughly 1–1.5× realtime: a 10-hour
book takes around 7–10 hours. You can keep using the window while it runs, and
<b>Stop</b>/resume whenever you like.</li>
<li><b>"Model files not found".</b> Download <code>kokoro-v1.0.onnx</code> and
<code>voices-v1.0.bin</code> from the
<a href="https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0">kokoro-onnx
releases</a> into the <code>models</code> folder, or point Settings at them. The smaller
<code>kokoro-v1.0.int8.onnx</code> is faster but sounds slightly worse.</li>
<li><b>A word is mispronounced.</b> Add it to the <a href="#dictionary">dictionary</a>,
or simply edit the text.</li>
<li><b>An odd pause.</b> Usually stray punctuation. Check the text, and adjust the sentence
and clause pauses.</li>
<li><b>Something is read that shouldn't be</b> (page numbers, captions, notes). Edit or delete
it in the <code>.txt</code> files before converting.</li>
<li><b>Sound quality.</b> Kokoro produces 24 kHz mono, which is a little less crisp than CD
audio. A higher bitrate won't improve on the model itself.</li>
<li><b>Errors</b> are shown in the Console. If a conversion fails part-way, fix the problem and
convert again; finished chapters are kept.</li>
<li><b>ffmpeg</b> must be installed and on your PATH to make <code>.m4b</code>,
<code>.m4a</code> and <code>.mp3</code> files.</li>
</ul>

<h2 id="tech"><a name="tech"></a>How it works (technical)</h2>
<h3>Pipeline</h3>
<pre>
EPUB ─ ebooklib + BeautifulSoup ─▶ chapters ─ text clean-up ─▶ NN Title.txt, cover.png, book.json
                                                        (you can edit these before converting)
.txt / .md / folder ─ Markdown parsing + clean-up ─▶ chapters ─▶ paragraphs
paragraph ─ NLTK sentence split ─ numbers ─ dictionary ─ Misaki or espeak-ng ─▶ phonemes
phonemes + voice style ─ Kokoro-82M (ONNX Runtime) ─▶ 24 kHz audio
chapter audio (cached WAV) ─ ffmpeg (AAC) + mutagen (cover) ─▶ .m4b / .m4a
</pre>
<h3>Engines and libraries</h3>
<table>
<tr><th>Kokoro-82M</th><td>An 82-million-parameter TTS model based on StyleTTS 2, released under
Apache 2.0. It turns phonemes plus a voice "style" vector into 24 kHz audio.
Voices are style vectors, so blending two voices is a weighted average of their vectors.</td></tr>
<tr><th>kokoro-onnx + ONNX Runtime</th><td>The engine used by this GUI: the model exported to
ONNX, run by Microsoft's ONNX Runtime. Fast on CPU, small, with no PyTorch needed.
It also handles splitting long text into batches (the model takes at most 510 phonemes at a
time) and the sentence/clause pauses.</td></tr>
<tr><th>Misaki</th><td>Kokoro's own grapheme-to-phoneme library, the one its training data
was made with. It tags each word's part of speech with spaCy (so "read" can be present or past),
looks words up in its own pronunciation lists, and asks espeak-ng only about words it doesn't
know. It writes each diphthong as one capital letter (<code>O</code> for the "o" in go,
<code>A</code>, <code>I</code>, <code>W</code>, <code>Y</code>) and uses <code>ʤ</code>,
<code>ʧ</code>. Used for English by both Kokoro engines, unless Phonemizer is set to espeak.</td></tr>
<tr><th>espeak-ng</th><td>Converts text to phonemes for other languages, for words Misaki doesn't
know, and for English when Phonemizer is set to espeak (via the <code>phonemizer</code> and
<code>espeakng-loader</code> packages, so no separate install is needed). It does no number
normalisation, which is why years, decimals, money and times are spelled out first (with
<code>num2words</code>).</td></tr>
<tr><th>PyTorch</th><td>The alternative Kokoro engine (<code>--engine torch</code> on
the command line): the original <code>kokoro</code> package. It's slower on CPU but can use
CUDA, ROCm, Intel XPU and Apple MPS GPUs.</td></tr>
<tr><th>edge-tts</th><td>Microsoft Edge's online "Read aloud" voices. Each paragraph is sent to
Microsoft and comes back as 24 kHz MP3, which is decoded and handled like Kokoro's audio. Four
paragraphs are requested at a time; a failed request is retried three times (after 2, 4 and
8 seconds) before the conversion stops. Custom SSML is blocked by the service, which is why
phoneme dictionary entries can't be used. The voice list is cached for a week in
<code>%LOCALAPPDATA%\\epub2tts-kokoro</code>.</td></tr>
<tr><th>trafilatura + readability</th><td>Find a web page's main text. trafilatura is used
first; readability (the algorithm behind Firefox's Reader View) is used instead when it finds
clearly more text, which happens when an article is split up by adverts or teasers.</td></tr>
<tr><th>Others</th><td><b>ebooklib</b>, <b>BeautifulSoup</b> and <b>lxml</b> read EPUBs;
<b>NLTK</b> (punkt) splits sentences; <b>numpy</b> and <b>soundfile</b> handle audio;
<b>ffmpeg</b> encodes AAC and writes chapter markers; <b>mutagen</b> embeds cover art;
<b>Pillow</b> saves covers; <b>PySide6</b> (Qt) is the GUI. Packages are managed with
<b>uv</b>.</td></tr>
</table>
<h3>Details</h3>
<ul>
<li><b>Dictionary phonemes</b> are written as standard IPA and converted when the dictionary
loads: stress marks move to just before their vowel, an English <code>r</code> becomes
<code>ɹ</code>, syllable dots and tie bars are dropped, and for Misaki the diphthongs become its
capital letters.</li>
<li><b>Dictionary with Misaki</b> (both engines): phoneme entries are passed to Misaki in its own
<code>[word](/phonemes/)</code> markup, so the words around them keep their context.</li>
<li><b>Dictionary with espeak-ng:</b> espeak-ng needs whole sentences to get context right
(on its own, a trailing "a" is read as the letter A). The sentence is phonemized with a made-up
stand-in word in place of each dictionary word, and the stand-ins' phonemes are then swapped
for the dictionary's. Respellings are plain text substitutions.</li>
<li><b>Caching:</b> each chapter's audio is stored as a WAV named after a hash of the chapter
text and every setting that affects the sound (including the dictionary's contents), so only
changed chapters are re-rendered.</li>
<li><b>Command line:</b> everything here is also available from a terminal: run
<code>uv run epub2tts-kokoro --help</code> in the program folder. For example
<code>uv run epub2tts-kokoro "My Book" --speaker bf_emma --output-mode chapters</code>, or
<code>--sample "Some text"</code>, <code>--phonemes "Some text"</code> and
<code>--dictionary my_words.txt</code> (repeat <code>--dictionary</code> to use several, most
important first).</li>
</ul>
"""


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("epub2tts-kokoro Help")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(820, 760)

        self._browser = QTextBrowser()
        self._browser.setOpenExternalLinks(True)
        self.apply_palette()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)

        layout = QVBoxLayout(self)
        layout.addWidget(self._browser)
        layout.addWidget(buttons)

    def apply_palette(self):
        """Pick link and note colours that suit the current (light or dark) theme."""
        css = HELP_CSS
        if self.palette().color(QPalette.ColorRole.Base).lightness() < 128:
            css += "a { color: #7fb0f0; } .tip { color: #aaa; } h2 { border-bottom: 1px solid #555; }"
        self._browser.document().setDefaultStyleSheet(css)
        self._browser.setHtml(HELP_HTML)
