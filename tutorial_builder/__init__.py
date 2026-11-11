"""
Builder of the narrated tutorial videos of a repository: for a project (the tutorials folder of a repository, described
by its tutorial_project.yaml) it reads the storyboards, the configurations and code of the repository they quote, and
the figures made from the real runs by the figure scripts of the project, synthesizes the narration offline, draws and
captures every frame, encodes the chapter videos with their subtitles, checks their narration, joins the chapters of
every series into one video with chapter markers in the output folder, and writes the index page that lists them. build_tutorials.py is its entry point (the build-tutorials command).
"""
