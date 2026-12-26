# Reviewed source configuration (2026-12-26)
 
`config.publish.reviewed.json` is a finite, reviewed source set for the cloud publish job, not a general third-party plugin allowlist.

- Existing upstream playlist collection policy remains unchanged; third-party executable plugins stay disabled.
- The two added exact MP4 URLs are official NOAA/NESDIS STAR satellite visualizations of the 2024 eclipse. They contain only a video track. [Official catalog](https://www.star.nesdis.noaa.gov/GOES/videos.php); [NOAA/NESDIS STAR product disclaimer and attribution](https://star.nesdis.noaa.gov/star/productdisclaimer.php). They are provided for informational use, not for operational warnings or disaster prevention. Each entry displays the NOAA/NESDIS STAR credit.
- New-search queries remain in the example discovery configuration, but are intentionally disabled in this reviewed publication input so a new unreviewed site is not automatically published.

Preview and publish using the same data directory:

```sh
python3 app.py publish --config config.publish.reviewed.json
python3 app.py publish --config config.publish.reviewed.json --push
```

For a direct media seed, optional `seed_labels` maps its exact URL to a title/category, enabling required provider attribution. It cannot approve a URL or skip robots, media probes or publication checks.

The static discovery M3U and catalog are available without loading remote code. The optional Python VOD adapter remains disabled until the app's remote Python loader can authenticate and verify downloaded code. The source review does not establish that untrusted third-party plugins are benign or that any media is playable in every Android environment.
