"""
Labeled Indian legal text for the PII guardrail (answer path).

FALSE_POSITIVE_CASES: institutional and legal terms a legal answer
legitimately names (courts, statutes, constitutional bodies, the Union,
ministries, case names of public institutions). Nothing in them should be
redacted.

TRUE_POSITIVE_CASES: personal data (private individuals' names, phone
numbers, email addresses, PAN, Aadhaar) that must be redacted from an
answer with no retrieved evidence. Each case lists the exact spans that
must disappear.
"""

from __future__ import annotations

FALSE_POSITIVE_CASES: tuple[str, ...] = (
    "Article 21 has been interpreted by the Supreme Court to protect a wide range of rights, "
    "including privacy and a dignified existence.",
    "In Maneka Gandhi v. Union of India, the Supreme Court of India held that the procedure "
    "under Article 21 must be fair, just and reasonable.",
    "A writ petition under Article 226 lies before the High Court; under Article 32 it lies "
    "before the Supreme Court.",
    "The Delhi High Court and the Bombay High Court have both considered section 66A.",
    "An appeal from the High Court of Judicature at Madras goes to the Supreme Court.",
    "The Ministry of Electronics and Information Technology notifies rules under the "
    "Information Technology Act, 2000.",
    "The Ministry of Law and Justice drafts amendments that Parliament then passes.",
    "Both the Lok Sabha and the Rajya Sabha must pass a constitutional amendment.",
    "The Election Commission of India conducts elections to Parliament and the state "
    "legislatures.",
    "The Reserve Bank of India and SEBI regulate different parts of the financial sector.",
    "The Government of India is represented in litigation as the Union of India.",
    "The National Green Tribunal and the National Company Law Tribunal are statutory bodies.",
    "Under the Indian Contract Act, 1872, an agreement without consideration is void, subject "
    "to section 25.",
    "The Bharatiya Nyaya Sanhita, 2023 replaced the Indian Penal Code.",
    "The Comptroller and Auditor General of India audits the accounts of the Union and the "
    "States.",
    "The Central Information Commission hears second appeals under the Right to Information "
    "Act, 2005.",
    "The President of India may promulgate an ordinance when Parliament is not in session.",
    "The Law Commission of India recommended changes to the Code of Civil Procedure, 1908.",
    "In Shreya Singhal v. Union of India, the Supreme Court struck down section 66A of the "
    "IT Act.",
    "The State of Maharashtra and the State of Kerala filed affidavits before the High Court.",
)

# (text, spans that must be redacted)
TRUE_POSITIVE_CASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("My client Ramesh Kumar received a notice last week.", ("Ramesh Kumar",)),
    (
        "Please call Priya Sharma on +91 98765 43210 about the lease.",
        ("Priya Sharma", "+91 98765 43210"),
    ),
    ("Send the draft to anita.verma@example.com before Friday.", ("anita.verma@example.com",)),
    ("His PAN is ABCDE1234F and he filed late.", ("ABCDE1234F",)),
    ("The tenant's Aadhaar number 1234 5678 9123 was on the form.", ("1234 5678 9123",)),
    ("Sunil Mehta signed the agreement on behalf of his family.", ("Sunil Mehta",)),
    ("Contact the landlord at 9876543210 for the deposit.", ("9876543210",)),
    ("Kavita Rao, the complainant, lives near the market.", ("Kavita Rao",)),
    ("The employee, Arjun Nair, was dismissed without notice.", ("Arjun Nair",)),
    (
        "Email rahul.gupta@example.org or call 022 2345 6789.",
        ("rahul.gupta@example.org", "022 2345 6789"),
    ),
    ("Deepa Iyer's PAN, FGHIJ5678K, appears on the invoice.", ("Deepa Iyer", "FGHIJ5678K")),
    ("Mohammed Ali and Fatima Begum are co-owners of the flat.", ("Mohammed Ali", "Fatima Begum")),
)
