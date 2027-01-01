# MyTube

New uploads from a list of YouTube channels, as a phone page with two daily queues.

- **2 PM (BC time):** every channel is checked. New videos from the `most queued` group go into the 2 PM queue.
- **5:30 PM:** only channels in that group with no upload yet that day are checked, for the 5:30 PM queue.

- **Refresh** on the page checks every channel right away. It starts the same workflow with a GitHub key that is saved only
  in that browser. Each one uses about 1,100 of the YouTube key's 10,000 daily units.

`refresh.py` does the checks from GitHub Actions and writes `site/data`. `folders.json` holds the groups; the Mac app
updates it. Watched marks and your own queue are saved only in the browser. The YouTube API key is an Actions secret.
