
text = """
Python is a programming language.
It is easy to learn.
Python is used in AI and machine learning.
It is also used for web development.
"""

words = text.split()

chunk_size = 6
overlap = 2

start = 0

while start < len(words):
    end = start + chunk_size
    chunk = words[start:end]

    print("Chunk:", " ".join(chunk))

    start += chunk_size - overlap
