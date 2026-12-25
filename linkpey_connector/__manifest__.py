{
    "name": "LinkPey - Publish to Messenger Channels",
    "summary": "Send products, blog posts and other website content to Telegram, Eitaa, Bale, "
               "Rubika, Soroush, iGap and Shad channels automatically when they are published",
    "version": "19.0.1.0.0",
    "category": "Website",
    "author": "LinkPey",
    "website": "https://linkpey.com",
    "license": "LGPL-3",
    "depends": ["website"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "views/linkpey_channel_views.xml",
        "views/linkpey_rule_views.xml",
        "views/linkpey_job_views.xml",
        "views/res_config_settings_views.xml",
        "views/menus.xml",
    ],
    "images": ["static/description/banner.png"],
    "installable": True,
    "application": True,
}
