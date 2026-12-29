"""Short first messages for the built-in workbenches. No session profiles."""

BUILTIN_IDS = ('development', 'office', 'finance', 'builder')


def team_tasks(english):
    """One guided, parallel task per built-in page, always in a normal chat."""
    def tr(zh, en):
        return en if english else zh

    def team(name, question, roles):
        prompt = tr(
            f'带我用 Umeko {name}，先问我{question}。需要资料时教我把文件或文件夹拖进聊天窗口再发送，没有就用示例。'
            f'请带我体验多智能体协同，说明分工并委派两个子智能体并行处理，{roles}。教我点任务卡看进度，等双方完成再核对汇总。无法委派请直说。',
            f'Guide me in Umeko. Ask {question}. If needed, show me how to drag a file or folder into chat and send it, or use an example. '
            f'Explain the split and delegate to two parallel subagents. {roles}. Show me how to open their task cards. '
            'Check both results before summarizing. Say if delegation is unavailable.')
        return dict(id='team', icon='tool-subagent', name=name, description=roles, prompt=prompt)

    return {
        'development': team(tr('做代码体检', 'Review code'),
                            tr('想检查哪个项目', 'which project to review'),
                            tr('一位找出代码隐患，另一位检查遗漏的测试', 'One looks for bugs, the other for missing tests')),
        'office': team(tr('策划一场活动', 'Plan an event'),
                       tr('想办什么活动', 'what event to plan'),
                       tr('一位安排活动流程，另一位准备物料清单和预算', 'One plans the agenda, the other lists supplies and costs')),
        'finance': team(tr('分析公司前景', 'Assess a company'),
                        tr('想了解哪家公司', 'which company to assess'),
                        tr('一位查找增长机会，另一位核查经营风险', 'One researches growth opportunities, the other checks business risks')),
        'builder': team(tr('设计工作台草图', 'Sketch a workbench'),
                        tr('平时常做什么工作', 'which routine to simplify'),
                        tr('一位梳理常用任务，另一位设计页面布局', 'One identifies common tasks, the other designs the layout')),
    }


def builder_board(english):
    def tr(zh, en):
        return en if english else zh

    return dict(id='builder', name=tr('搭建工作台', 'Workbench Studio'),
                description=tr('把常做的事变成快捷任务', 'Give your routine a shortcut'),
                placeholder=tr('说说你平时经常做的事…', 'What do you often need help with?'),
                role='', tasks=[
                    dict(id='workbench', icon='grid', name=tr('搭建工作台', 'Build a workbench'),
                         description=tr('把常用任务放在同一页，点一下就能开始', 'Put your everyday tasks together on one page'),
                         prompt=tr('帮我搭建一个工作台，先问我平时最常做哪件事。', 'Help me build a workbench. Ask what I do most often.')),
                    dict(id='card', icon='layout', name=tr('设计快捷卡片', 'Design a card'),
                         description=tr('定制封面、配色和每个按钮要做的事', 'Choose the artwork, colors and what each button does'),
                         prompt=tr('带我设计一张工作台卡片，先问我想放哪些常用任务，再给我看效果。', 'Help me design a workbench card. Ask about shortcuts first, then show me a preview.')),
                    dict(id='cowork', icon='cowork-mode', name=tr('搭建协同办公场景', 'Create an assistant'),
                         description=tr('做一个帮你写周报、整理资料的助手', 'Make an assistant for a recurring job'),
                         prompt=tr('帮我搭建一个协同办公场景，先问我想让助手做什么。', 'Help me build a Cowork assistant. Ask about my workflow.')),
                ])


def first_message(board, task, text, english):
    """Keep the guidance in the first user message, out of global agent settings."""
    guide = ('Show me how to use Umeko as we go, one step at a time. If you need files, show me how to drag '
             'a file or folder into the chat and press Send. Offer an example if I have none.' if english else
             '请边做边教我用 Umeko，每次教一步。需要资料时，提醒我把文件或文件夹拖进聊天窗口，点发送就行。没有资料就用示例带我试试。')
    if task:
        return task['prompt'] + ' ' + guide
    return board['role'] + ' ' + guide + '\n\n' + text.strip()


def presets(english):
    def tr(zh, en):
        return en if english else zh

    def task(key, icon, name, description, prompt):
        return dict(id=key, icon=icon, name=name, description=description, prompt=prompt)

    return [
        dict(id='development', name=tr('开发工作台', 'Development'),
             role=tr('你是我的开发搭档。', 'Be my development partner.'),
             description=tr('把想法做成能用的作品', 'Turn an idea into a working app'),
             placeholder=tr('想做个什么？用自己的话描述就好…', 'What would you like to build?'),
             tasks=[
                 task('website', 'globe', tr('做个网页', 'Build a website'),
                      tr('个人主页、产品介绍或活动邀请函', 'A portfolio, product page or invitation'),
                      tr('你是我的网页设计师，先问我想做什么网页。', 'Be my web designer. Ask what kind of page I want.')),
                 task('utility', 'grid', tr('做个小工具', 'Make a small tool'),
                      tr('把重复的工作交给电脑', 'Automate a repetitive task'),
                      tr('你是我的开发搭档，先问我想省掉哪项重复工作。', 'Be my developer. Ask which repetitive task I want to automate.')),
                 task('debug', 'tool-auto-repair', tr('修复报错', 'Fix an error'),
                      tr('看懂出错原因，找到解决办法', 'Find the cause and work through a fix'),
                      tr('你是我的排错助手，请先让我发来报错信息或截图。', 'Be my debugging partner. First ask for the error or a screenshot.')),
                 task('game', 'spark', tr('做个小游戏', 'Make a game'),
                      tr('从玩法出发，做一个能玩的小游戏', 'Turn a game idea into a playable prototype'),
                      tr('你是游戏开发者，先问我喜欢什么玩法。', 'Be my game developer. Ask what gameplay I have in mind.')),
                 task('explain', 'code', tr('看懂代码', 'Explain some code'),
                      tr('用简单的例子讲清楚代码怎么运行', 'Walk through the code with examples'),
                      tr('你是编程老师，请先问我要看哪段代码，用大白话讲解。', 'Be my coding tutor. Ask for the code and explain it in plain language.')),
                 task('design', 'layout', tr('改进界面', 'Improve a design'),
                      tr('让页面更美观、更好用', 'Make a screen clearer and easier to use'),
                      tr('你是界面设计师，先问我想改哪个页面。', 'Be my interface designer. Ask which screen I want to improve.')),
             ]),
        dict(id='office', name=tr('办公工作台', 'Office'),
             role=tr('你是我的办公助手。', 'Be my office assistant.'),
             description=tr('轻松整理资料和日常文档', 'Organize notes and everyday documents'),
             placeholder=tr('今天想完成哪件工作？', 'What would you like to get done?'),
             tasks=[
                 task('weekly', 'file-text', tr('写周报', 'Write a weekly update'),
                      tr('整理本周成果、难点和下周计划', 'Summarize progress, blockers and next steps'),
                      tr('你是我的周报写作助手，先问我这周做了哪些事。', 'Help write my weekly update. First ask what I worked on this week.')),
                 task('minutes', 'mic', tr('整理会议纪要', 'Summarize a meeting'),
                      tr('提炼会议结论、负责人和待办事项', 'Extract decisions, owners and action items'),
                      tr('你是会议记录员，先请我提供会议笔记或录音。', 'Be my meeting secretary. Ask for the meeting notes or recording.')),
                 task('slides', 'file-presentation', tr('做演示文稿', 'Create a presentation'),
                      tr('把零散的想法变成一份清晰的演示', 'Shape rough notes into a clear presentation'),
                      tr('你是演示文稿设计师，先问我给谁讲什么。用内置模板做可编辑的汇报。',
                         'Ask who and what the talk is for. Use the report template for work slides.')),
                 task('email', 'send', tr('写邮件', 'Draft an email'),
                      tr('根据对象和目的，写出得体的邮件', 'Choose the right wording for the recipient'),
                      tr('你是我的邮件助手，先问我想给谁写、要说什么。', 'Be my email editor. Ask who I am writing to and why.')),
                 task('sheet', 'file-table', tr('整理表格', 'Organize a spreadsheet'),
                      tr('清理数据、合并表格或汇总统计', 'Clean, merge or summarize your data'),
                      tr('你是表格处理助手，先请我提供表格并说明想要的结果。', 'Be my spreadsheet assistant. Ask for the data and desired result.')),
                 task('plan', 'bulb', tr('拟一份方案', 'Draft a proposal'),
                      tr('梳理目标、步骤和时间安排', 'Outline objectives, steps and a timeline'),
                      tr('你是我的策划搭档，先问我想达成什么目标。', 'Be my planning partner. Ask what I want to achieve.')),
             ]),
        dict(id='finance', name=tr('财经分析工作台', 'Financial analysis'),
             role=tr('你是我的财经分析助手。', 'Help me understand financial topics.'),
             description=tr('看懂数字背后的生意', 'Understand the business behind the numbers'),
             placeholder=tr('想了解哪家公司、行业或财经话题？', 'Which company, industry or topic interests you?'),
             tasks=[
                 task('report', 'file-spreadsheet', tr('读懂财报', 'Read a financial report'),
                      tr('看懂收入、利润和现金流的变化', 'Understand revenue, profit and cash flow'),
                      tr('你是财报分析师，先问我想看哪家公司的哪期财报。', 'Be my financial analyst. Ask which company and reporting period to review.')),
                 task('company', 'building', tr('分析一家公司', 'Research a company'),
                      tr('了解它靠什么赚钱，有哪些风险', 'Explore its business model and risks'),
                      tr('你是企业研究员，先问我想了解哪家公司。', 'Be my business analyst. Ask which company I want to understand.')),
                 task('industry', 'layers', tr('了解行业趋势', 'Explore an industry'),
                      tr('梳理市场变化和主要参与者', 'Explore market changes and key players'),
                      tr('你是行业研究员，先问我关注哪个行业。', 'Be my industry researcher. Ask which sector interests me.')),
                 task('compare', 'diff', tr('对比两家公司', 'Compare two companies'),
                      tr('用相同口径比较经营表现', 'Compare performance on the same basis'),
                      tr('你是商业分析师，先问我想比较哪两家公司。', 'Be my business analyst. Ask which two companies to compare.')),
                 task('news', 'globe', tr('解读财经新闻', 'Explain financial news'),
                      tr('讲清事件背景和可能的影响', 'Get context and understand possible effects'),
                      tr('你是财经编辑，先请我发来想看懂的新闻。', 'Be my financial news editor. Ask for the story I want to understand.')),
                 task('budget', 'file-table', tr('梳理收支', 'Review income and costs'),
                      tr('分类汇总账单，找出主要开销', 'Group expenses and find the largest costs'),
                      tr('你是我的记账助手，先问我想整理哪个时段的收支。', 'Be my bookkeeping assistant. Ask which period to review.')),
             ]),
    ]
