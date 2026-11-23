(function (app) {
    app.controller('indexCtrl', function ($scope, $rootScope, $http, global, $timeout) {
        $scope.picArr = [];
        $scope.flag = false;
        $scope.hengfu1 = [];
        $scope.headerTopImgs = [];
        $scope.LPics = [];
        $scope.RPics = [];
        if (isBig5()) {
            $scope.footer_chinesegov_url = "tp://big5.www.gov.cn/gate/big5/www.gov.cn/";
        } else {
            $scope.footer_chinesegov_url = "tp://www.gov.cn/";
        }
        global.getCDN({ url: '/advertisementsShow/getAdvShowList' }, function (data) {
            if (data.rptCode == 200 && data.data != undefined) {
                var rows = data.data;
                for (var i = 0; i < rows.length; i++) {
                    if (rows[i].advType == 1) {
                        $scope.piao_left1 = rows[i];
                        $("#piaoLeft1").addClass("piao-show");
                        $scope.picArr.push(rows[i])
                    } else if (rows[i].advLocation == "L2") {
                        $scope.piao_left2 = rows[i];
                        $("#piaoLeft2").addClass("piao-show");
                    } else if (rows[i].advLocation == "L3") {
                        $scope.piao_left3 = rows[i];
                        $("#piaoLeft3").addClass("piao-show");
                    } else if (rows[i].advLocation == "R1") {
                        $scope.piao_right1 = rows[i];
                        $("#piaoRight1").addClass("piao-show");
                    } else if (rows[i].advLocation == "R2") {
                        $scope.piao_right2 = rows[i];
                        $("#piaoRight2").addClass("piao-show");
                    } else if (rows[i].advLocation == "R3") {
                        $scope.piao_right3 = rows[i];
                        $("#piaoRight3").addClass("piao-show");
                    } else if (rows[i].advLocation == "F1") {
                        $scope.piao_fudong = rows[i];
                        $("#piaoFuDong").addClass("piao-show");
                    } else if (rows[i].advLocation == "B1") {
                        // 横幅上
                        $scope.hengfu1.push(rows[i]);
                        $("#hengFu1").addClass("hengfu-show");
                    } else if (rows[i].advLocation == "B2") {
                        $scope.hengfu2 = rows[i];
                        $("#hengFu2").addClass("hengfu-show");
                    } else if (rows[i].advLocation == "B3") {
                        $scope.hengfu3 = rows[i];
                        $("#hengFu3").addClass("hengfu-show mt25");
                    } else if (rows[i].advLocation == "T1") {
                        // 首页置顶图片
                        $scope.headerTopImgs.push(rows[i]);
                    }else if (rows[i].advLocation == "LEFT") {
                        // 横幅左边
                        $scope.LPics.push(rows[i]);
                        $("#leftHengFu").addClass("hengfu-show");
                    } else if (rows[i].advLocation == "RIGH") {
                        // 横幅右边
                        $scope.RPics.push(rows[i]);
                        $("#rightHengFu").addClass("hengfu-show");
                    }
                }
                // 置顶图片选取第一个
                if ($scope.headerTopImgs.length) {
                    $scope.headerTopImg = $scope.headerTopImgs[0];
                    $("#header-top-img").addClass("hengfu-show");
                }
                $scope.pcLength = $scope.picArr.length
                // if ($scope.pcLength > 4) {
                //     $scope.flag = true
                // } else {
                //     $scope.flag = false
                // }
                $scope.ImgWidth=245;
                if ($scope.pcLength > 4) {
                    $scope.flag = true;
                    $scope.ImgWidth=245;
                } else {
                    $scope.flag = false;
                    if($scope.pcLength ==3){
                        $scope.ImgWidth=336;
                    }else if($scope.pcLength ==2){
                        $scope.ImgWidth=518;
                    }else if($scope.pcLength ==1){
                        $scope.ImgWidth=980;
                    }else{
                        $scope.ImgWidth=245;
                    }
                }
                // console.log($scope.picArr)
            } else {
                console.log(data);
            }
        }, function (data) {
            console.log(data);
        });
        $scope.telephoneBox = false;
        $scope.jinrongImg = false;
        // 通用函数，用于阻止事件传播并设置显示状态
        function handleShow(e, showVar) {
            if (e && e.stopPropagation) {
                e.stopPropagation();
            } else {
                window.event.cancelBubble = true;
            }
            $scope[showVar] = true;
        }

        $scope.showConsumerLine = function(e) {
            handleShow(e, 'telephoneBox');
        };

        $scope.showJinrongImg = function(e) {
            handleShow(e, 'jinrongImg');
        };

        $scope.preventClose = function(e) {
            if (e && e.stopPropagation) {
                e.stopPropagation();
            } else {
                window.event.cancelBubble = true;
            }
        };

        // 监听文档点击事件，关闭所有显示的元素
        $(document).on('click', function() {
            $scope.$apply(function() {
                $scope.telephoneBox = false;
                $scope.jinrongImg = false;
            });
        });

        $scope.indexCtrlClick = function() {
            $scope.telephoneBox = false;
            $scope.jinrongImg = false;
        };
        
          // 关闭飘窗
          $scope.closeImage = function(index,val) {
            // 根据index找到对应的hengfu对象
            if(val == 'left'){
                var hengfu = $scope.LPics[index];
                hengfu.showLeftImg = !hengfu.showLeftImg;
            }else {
                var hengfu = $scope.RPics[index];
                hengfu.showRightImg = !hengfu.showRightImg;
            }
             
        };
        /*固定飘窗*/
        $(function () {
            $('.piao-left1-close').click(function () {
                $('.piao-left1').hide();
            });
            $('.piao-left2-close').click(function () {
                $('.piao-left2').hide();
            });
            $('.piao-left3-close').click(function () {
                $('.piao-left3').hide();
            });
            $('.piao-right1-close').click(function () {
                $('.piao-right1').hide();
            });
            $('.piao-right2-close').click(function () {
                $('.piao-right2').hide();
            });
            $('.piao-right3-close').click(function () {
                $('.piao-right3').hide();
            });
        })

        /*浮动飘窗*/
        // $('#piaoFuDong').autoMove({ angle: -Math.PI/4, speed: 100 });
        $("#piaoFuDong").floatAd({
            speed: 20 //漂浮速度 单位毫秒
        });
        $(function () {
            $('.piao-fudong-close').click(function () {
                $('.piao-fudong').hide();
            })
        })


        //index-图片新闻
        $scope.$on('SelectDocImageByItemUUIds_910206', function (evt, res) {
            var fd = global.getItemListByName(res.data, "图片新闻");
            if (fd != undefined) {
                $scope.index_tupianxinwen = global.parseItemDocImageInfoVOList(fd, fd.itemId, 3);
                if($scope.index_tupianxinwen.length) {
                    for(var j = 0; j< $scope.index_tupianxinwen.length; j++){
                        if($scope.index_tupianxinwen[j].isTitleLink == 1) $scope.index_tupianxinwen[j].titleJumpUrl = $scope.index_tupianxinwen[j].titleLink;
                        else $scope.index_tupianxinwen[j].titleJumpUrl = '/cn/view/pages/ItemDetail.html?docId='+$scope.index_tupianxinwen[j].docId+'&itemId='+$scope.index_tupianxinwen[j].itemId;
                    }
                }
                $scope.$watch("$viewContentLoaded", function () {
                    $timeout(function () {
                        jQuery(".slideBox").slide({
                            mainCell: ".bd ul",
                            effect: "leftLoop",
                            autoPlay: "true",
                            trigger: "click",
                            easing: "swing",
                            delayTime: "500",
                            mouseOverStop: "true",
                            pnLoop: "true",
                            startFun: function (i) {
                                $(".slideBox .hd").children(".slide-title").hide()
                                $(".slideBox .hd").children(".slide-title").eq(i).show();
                            }
                        });
                        $(".slideBox-bd-li").show();
                    });
                });
            }
        });

        global.getItemIdByName2("新闻资讯", 1, function (itemId) {
            $scope.index_xinwenzixunPId = itemId;
            global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { itemId: itemId } }, function (data) {
                if (data.rptCode == 200) {
                    var fd = global.getItemListByName(data.data, "政策解读");
                    if (fd != undefined) {
                        $scope.index_zhengcejiedu_item = global.parseItemUrl2(fd);
                    }
                } else {
                    console.log(data);
                }
            }, function (data) {
                console.log(data);
            });
        });
        global.getItemIdByName2("互动交流", 1, function (itemId) {
            $scope.index_hudongjiaoliuPId = itemId;

            global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { "itemId": itemId } }, function (data) {
                if (data.rptCode == 200) {
                    global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { "itemId": global.getItemIdByName(data.data, "政务咨询") } }, function (data) {
                        if (data.rptCode == 200) {
                            var fd = global.getItemListByName(data.data, "我要咨询");
                            $scope.index_woyaozixun_item = global.parseItemUrl2(fd, itemId);
                        } else {
                            console.log(data);
                        }
                    }, function (data) {
                        console.log(data);
                    });
                } else {
                    console.log(data);
                }
            }, function (data) {
                console.log(data);
            });
        });
        //获取栏目文章列表(首页栏目专用)-监管动态、公告通知、政策解读、征求意见、行政许可、行政处罚
        global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemUUId', params: { pageSize: 7, orderBy: "item" } }, function (res) {
            if (res.rptCode == 200) {
                var fd = global.getItemListByName(res.data, "监管动态");
                if (fd != undefined) {
                    $scope.index_jianguandongtai_item = global.parseItemUrl2(fd);
                    $scope.jgdt_brief = fd.docInfoVOList[0];
                    $scope.jgdt_brief_itemId = fd.itemId;
                    //监管动态第一条没有摘要时居中
                    if (fd.docInfoVOList[0].docSummary == "" || fd.docInfoVOList[0].docSummary == undefined) {
                        $(".jgdt-brief").css("padding-top", "25px");
                        $(".jgdt-brief-title").css("background-image", "none");
                    }
                    $scope.jgdt_brief_docSummary_xiangqing = "[详情]";
                    for (i = 0; i < 7; i++) {
                        fd.docInfoVOList[i].itemId = fd.itemId;
                    }
                    $scope.jianguandongtai = fd.docInfoVOList.slice(1, 7);
                }

                fd = global.getItemListByName(res.data, "公告通知");
                if (fd != undefined) {
                    $scope.index_gonggaotongzhi_item = global.parseItemUrl2(fd);
                    $scope.gonggaotongzhi = global.parseItemDocInfoVOList(fd, fd.itemId, 6);
                }

                fd = global.getItemListByName(res.data, "政策法规");
                if (fd != undefined) {
                    $scope.index_zhengcefagui_item = global.parseItemUrl2(fd);
                }

                fd = global.getItemListByName(res.data, "政策解读");
                if (fd != undefined) {
                    $scope.index_zhengcejiedu = global.parseItemDocInfoVOList(fd, fd.itemId, 6);
                }
                fd = global.getItemListByName(res.data, "征求意见");
                if (fd != undefined) {
                    $scope.zhengqiuyijian = global.parseItemDocInfoVOList(fd, fd.itemId, 6);
                }
                global.getItemIdByName2("互动交流", 1, function (itemId) {
                    fd = global.getItemListByName(res.data, "征求意见");
                    if (fd != undefined) {
                        $scope.index_zhengqiuyijian_item = global.parseItemUrl2(fd, itemId);
                        $scope.zhengqiuyijian = global.parseItemDocInfoVOList(fd, fd.itemId, 6);
                    }
                });

                function ScrolltextLeft () {

                    var scroll_end = document.getElementById('scroll_end')
                    var scroll_begin = document.getElementById('scroll_begin')
                    var scroll_div = document.getElementById('scroll_div')
                    var speed = 20;
                    function Marquee () {
                        if (scroll_end.offsetWidth - scroll_div.scrollLeft <= 0) {
                            scroll_div.scrollLeft -= scroll_begin.offsetWidth;
                        }
                        else {
                            scroll_div.scrollLeft++
                        }

                    }
                    var mymar = setInterval(Marquee, speed)
                    scroll_div.onmouseover = function () {
                        clearInterval(mymar);
                    }
                    scroll_div.onmouseout = function () {
                        mymar = setInterval(Marquee, speed)
                    }
                }

                // 图片飘窗轮播
                function ScrollPictureLeft () {
                    var scroll_picEnd = document.getElementById('scroll_picEnd')
                    var scroll_picStart = document.getElementById('scroll_picStart')
                    var scroll_picDiv = document.getElementById('scroll_picDiv')
                    var speed = 20;
                    function MarqueePic () {
                        if (scroll_picEnd.offsetWidth - scroll_picDiv.scrollLeft <= 0) {
                            scroll_picDiv.scrollLeft -= scroll_picStart.offsetWidth;
                        }
                        else {
                            scroll_picDiv.scrollLeft++
                        }
                    }
                    mymars = setInterval(MarqueePic, speed)
                    scroll_picDiv.onmouseover = function () {
                        clearInterval(mymars);
                    }
                    scroll_picDiv.onmouseout = function () {
                        mymars = setInterval(MarqueePic, speed)
                    }
                    $('#scollLeft').on('mouseout', function () {
                        if (event.relatedTarget !== null) {
                            mymars = setInterval(MarqueePic, speed)
                            $('#scollLeft').css({
                                'opacity': '0.4'
                            })
                        }
                    })
                    $('#scollLeft').on('mouseover', function () {
                        clearInterval(mymars);
                        $('#scollLeft').css({
                            'filter': 'alpha(opacity = 100)',
                            'opacity': '1'
                        })
                    })
                    $('#scollLeft').on('click', function () {
                        scroll_picDiv.scrollLeft -= 265
                        if (scroll_picDiv.scrollLeft <= 0) {
                            scroll_picDiv.scrollLeft = scroll_picStart.offsetWidth - scroll_picDiv.scrollLeft
                        }
                    })
                    $('#scollRight').on('mouseout', function () {
                        if (event.relatedTarget !== null) {
                            mymars = setInterval(MarqueePic, speed)
                            $('#scollRight').css({
                                'opacity': '0.4'
                            })
                        }
                    })
                    $('#scollRight').on('mouseover', function () {
                        clearInterval(mymars);
                        $('#scollRight').css({
                            'filter': 'alpha(opacity = 100)',
                            'opacity': '1'
                        })
                    })
                    $('#scollRight').on('click', function () {
                        if (scroll_picEnd.offsetWidth - scroll_picDiv.scrollLeft <= 0) {
                            scroll_picDiv.scrollLeft -= scroll_picStart.offsetWidth;
                        }
                        scroll_picDiv.scrollLeft += 265
                    })
                }

                $scope.$watch('$viewContentLoaded', function () {
                    ScrolltextLeft();
                    $timeout(function () {
                        if ($scope.flag) {
                            ScrollPictureLeft();
                        }
                    }, 100)
                });
            } else {
                console.log(res);
            }
        }, function (res) {
            console.log(res);
        });
        // 获取统计数据
        global.getCDN({ url: '/item/getWebMenuItem', params: { lang: "CN" } }, function (res) {
            if (res.rptCode == 200) {
                    var itemId_tongjishuju = global.getItemIdByName(res.data, "统计数据");
                    var itemId_shizhengyaowen = global.getItemIdByName(res.data, "新闻资讯");
                    global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { pageSize: 10, itemId: itemId_tongjishuju } }, function (res) {
                        if (res.rptCode == 200) {
                            var fd = global.getItemListByName(res.data, "统计信息");
                            if (fd != undefined) {
                               $scope.tongjixinxi = global.parseItemDocInfoVOList(fd, fd.itemId, 6);
                               $scope.tongjixinxi_item = global.parseItemUrl2(fd);
                            }
                        }
                    })
                    global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { pageSize: 10, itemId: itemId_shizhengyaowen } }, function (res) {
                        if (res.rptCode == 200) {
                            var fd = global.getItemListByName(res.data, "时政要闻");
                            if (fd != undefined) {
                               $scope.shizhengyaowen = global.parseItemDocInfoVOList(fd, fd.itemId, 8);
                               $scope.shizhengyaowen_item = global.parseItemUrl2(fd);
                            }
                        }
                    })
            }
        })
        
        $scope.getWidth = function (arrLength) {
            var imageWidth  = ''
            if (arrLength > 4) {
                imageWidth  = '245px'
            }else if(arrLength  == 4){
                imageWidth  = '247.25px'
            } else if (arrLength == 3) {
                imageWidth  = '338px'
            } else if (arrLength == 2) {
                imageWidth  = '519.5px'
            } else {
                imageWidth  = '1056px'
            }
            return imageWidth
        }
        $scope.$on('SelectDocByItemUUIdsAndChild_zcfg', function (evt, data) {
            global.getItemIdByName2("政务信息", 1, function (itemId) {
                global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { itemId: itemId } }, function (data) {
                    if (data.rptCode == 200) {
                        var fd = global.getItemListByName(data.data, "政策法规");
                        if (fd != undefined) {
                            $scope.zhengcefaguiId = fd.itemId;
                        }
                    } else {
                        console.log(data);
                    }
                }, function (data) {
                    console.log(data);
                });
            });
            $scope.index_zhengcefagui = data.data.slice(0, 6);
        });
        $scope.$on('SelectItemAndDocByItemPId_zwxx', function (evt, res) {
            var fd = global.getItemListByName(res.data, "政府信息公开");
            if (fd != undefined) {
                $scope.index_zhengfuxinxigongkai = global.parseItemUrl2(fd);
            }
            var fd = global.getItemListByName(res.data, "行政许可");
            if (fd != undefined) {
                $scope.index_xingzhengxuke_item = global.parseItemUrl2(fd);
            }
            fd = global.getItemListByName(res.data, "行政处罚");
            if (fd != undefined) {
                $scope.index_xingzhengchufa_item = global.parseItemUrl2(fd);
            }
        });
        global.getCDN({ url: '/DocInfo/SelectDocByItemUUIdsAndChild', params: { itemUUIds: "8401,8402,8403,8404,8406,8409", pageSize: 50, orderBy: "builddate" } }, function (data) {
            if (data.rptCode == 200) {
                //console.log(data.data)
                // $scope.zfxx_zuijingengxin = data.data.slice(0, 6);
                // 按着发文时间进行排序兼容
                var zfxxArr = data.data.slice(0, 6);
                var zfxxArrlen = zfxxArr.length
                for (var i = 0; i < zfxxArrlen - 1; i++) {
                    for (var j = 0; j < zfxxArrlen - 1 - i; j++) {
                        if (new Date(zfxxArr[j].publishDate.replace(/-/g, '/')).getTime() < new Date(zfxxArr[j + 1].publishDate.replace(/-/g, '/')).getTime()) {
                            var temp = zfxxArr[j]
                            zfxxArr[j] = zfxxArr[j + 1];
                            zfxxArr[j + 1] = temp
                        }
                    }
                }         
                    // $scope.zfxx_zuijingengxin = zfxxArr;
                    $scope.zfxx_zuijingengxin = exp2019(zfxxArr);
                  
                    // change年报
                    // for (var k = 0,len= $scope.zfxx_zuijingengxin.length; k <len; k++) {
                    //     var matchData =  $scope.zfxx_zuijingengxin[k].docSubtitle.replace(/[^0-9]+/g, "");
                    //     $scope.zfxx_zuijingengxin[k].year = matchData;
                    //     if ( $scope.zfxx_zuijingengxin[k].year != '') {
                    //         if ( ($scope.zfxx_zuijingengxin[k].year-0) > 2019) {
                    //             $scope.isgtyear = true;
                    //         } else {
                    //             $scope.isgtyear = false;
                    //         }
    
                    //     }
                    // }
                    // change年报
                            
            } else {
                console.log(data);
            }
        }, function (data) {
            console.log(data);
        });
        $scope.$on('SelectItemAndDocByItemUUId_shouye', function (evt, res) {
            for (var i = 0; i < res.data.length; i++) {
                if (res.data[i].itemUUid == 91030401) {
                    $scope.index_xingzhengxuke = global.parseItemDocInfoVOList(res.data[i], res.data[i].itemId, 6);
                    $scope.index_xingzhengxuke_generaltype = res.data[i].generaltype;
                } else if (res.data[i].itemUUid == 91030501) {
                    $scope.index_xingzhengchufa = global.parseItemDocInfoVOList(res.data[i], res.data[i].itemId, 6);
                }
            }
        });

        $rootScope.testImage = '/cn/static/images/common/xinwenfabuDefault.jpg'

        var guowuyuan_url = '', guowuyuan_type = -1, guowuyuanActionFlag = false;

        // index页面-国务院信息-发请求
        $scope.getOrgGovData = function(){
            jQuery.ajax({
                url: guowuyuan_url,
                dataType: "jsonp",
                jsonp: "pushInfoJsonpCallBack",
                jsonpCallback: "pushInfoJsonpCallBack",
                //timeout: 500,
                success: function (data) {
                    $scope.guowuyuan = data.slice(0, 8);
                    if(guowuyuan_type) localStorage.setItem("org_gov_data",JSON.stringify($scope.guowuyuan));
                    else localStorage.setItem("org_big5_data",JSON.stringify($scope.guowuyuan));
                },
                error: function () {
                    $scope.guowuyuan = [];
                }
            });
        }

        /*index页面-国务院信息-格式化请求参数*/
        if (isBig5()) {
            if(localStorage.getItem("org_big5_data")) $scope.guowuyuan = JSON.parse(localStorage.getItem("org_big5_data"));
            if (isHttps()) {
                guowuyuanActionFlag = false;
            } else {
                guowuyuan_url = 'http://big5.www.gov.cn/gate/big5/www.gov.cn/pushinfo/v150203/pushinfo.jsonp';
                guowuyuanActionFlag = true;
            }
            guowuyuan_type = 0;
        } else {
            if(localStorage.getItem("org_gov_data")) $scope.guowuyuan = JSON.parse(localStorage.getItem("org_gov_data"));
            if (isHttps()) {
                guowuyuan_url = 'https://www.gov.cn/pushinfo/v150203/pushinfo.jsonp';
            } else {
                guowuyuan_url = 'http://www.gov.cn/pushinfo/v150203/pushinfo.jsonp';
            }
            guowuyuan_type = 1;
            guowuyuanActionFlag = true;
        }

        // 首页巡视举报图片显隐
        // $scope.piaoJuBaoFlag = true;
        // $("#piaoJuBao").css("top",$("#xunshijubaoPosition").offset().top + "px");


        // 获取纪检监察举报外链url，国务院信息缓存数据
        global.getCDN({ url: '/Skin/getSysParams' }, function (res) {
            if (res.rptCode == 200) {
                $scope.index_jijianjiancha_url = res.data.jcjb_url;

                // 首页巡视举报图片显隐
                // if(res.data.xsjb_img_flag != 1) $scope.piaoJuBaoFlag = false;
                // else {
                //     var timer = setTimeout(function(){
                //         if($("body").hasClass("grayscale")) {
                //             $("body").removeClass("grayscale");
                //             $("html").addClass("grayscale");
                //         }
                //         clearTimeout(timer);
                //     },1000)
                // }

                
                // 简体域名，才缓存简体数据
                if(guowuyuan_type) {
                    if(res.data.org_gov_data) {
                        localStorage.setItem("org_gov_data",JSON.stringify(eval(res.data.org_gov_data)));
                        $scope.guowuyuan = JSON.parse(localStorage.getItem("org_gov_data"));
                    }
                }
                if(res.data.org_big5_data) {
                    localStorage.setItem("org_big5_data",JSON.stringify(eval(res.data.org_big5_data)));
                    if(!guowuyuan_type) $scope.guowuyuan = JSON.parse(localStorage.getItem("org_big5_data"));
                }
            }
            if(guowuyuanActionFlag) $scope.getOrgGovData();
        })


        //index页面-派出机构-发请求
        global.getCDN({ url: '/OrgInfo/SelectOrg' }, function (data) {
            if (data.rptCode == 200) {
                $scope.index_paichujigou_span = data.data;
                for (var i = 0; i < data.data.length; i++) {
                    if (data.data[i].orgName == '总会') {
                        $scope.index_pcjg = data.data[i];
                        break;
                    }
                }
            } else {
                console.log(data);
            }
        }, function (data) {
            console.log(data);
        });
        $scope.$on('getLeftMenuItem_jggk', function (evt, res) {
            var fd = global.getItemListByName(res.data, "派出机构");
            if (fd != undefined) {
                $scope.index_paichujigou_item = global.parseItemUrl2(fd);
            }
        });

        $scope.clickGov = function (title,pubDate) {
          $http({
            method: 'get',
            url: global.apiUrl_dev + '/DocInfo/pushinfoCount',
            params:{ "title":title, "pubDate":pubDate}
            
          }).success(function (res) {
            
          }).error(function (err) {
            console.log('错误提示信息：', err);
          })
        }
        //inde-政府年度报表
        global.getItemIdByName2("专题专栏", 1, function (itemId) {
            global.getCDN({ url: '/DocInfo/SelectItemAndDocByItemPId', params: { itemId: itemId } }, function (data) {
                if (data.rptCode == 200) {
                    var fd = global.getItemListByName(data.data, "政府网站年度报表");
                    if (fd != undefined) {
                        $scope.index_niandubaobiao_item = global.parseItemUrl2(fd);
                    }
                } else {
                    console.log(data);
                }
            }, function (data) {
                console.log(data);
            });
        });


        $scope.index_guowuyuan_url = "tp://www.gov.cn/xinwen/2018-09/20/content_5323786.htm";
        $scope.index_fangguanfu_url = "tp://www.gov.cn/zhuanti/2017fgfzt/index.htm";

        global.getCDN({ url: '/advertisementsShow/getAdvShowList' }, function (data) {
            // 百度app不弹窗
            // var ua = navigator.userAgent.toLocaleLowerCase();
            if (data.rptCode == 200) {
                var rows = data.data;
                for (var i = 0; i < rows.length; i++) {
                    if (rows[i].advLocation == "P1") {
                        // if(ua.match(/baiduboxapp/)!= null) {
                        //    return;
                        // }else{
                        window.open('/cn/view/pages/index/tanchuang.html', '', "left=0,top=0,width=400,height=240,toolbar=no,location=no,directorite=no,status=no,menubar=no,titlebar=no,resizable=no");
                        //    }
                    }
                }
            } else {
                console.log(data);
            }

            // if (data.rptCode == 200) {
            //     var rows = data.data;
            //     for (var i = 0; i < rows.length; i++) {
            //         if (rows[i].advLocation == "P1") {
            //             window.open('/cn/view/pages/index/tanchuang.html', '', "left=0,top=0,width=400,height=240,toolbar=no,location=no,directorite=no,status=no,menubar=no,titlebar=no,resizable=no");
            //         }
            //     }
            // } else {
            //     console.log(data);
            // }
        }, function (data) {
            console.log(data);
        });

        $scope.$on('getWebMenuItem', function (evt, res) {
            //首页栏目名称、描述、关键字、种类
            var fd = global.getItemListByName(res.data, "首页");
            if (fd != undefined) {
                $("head > meta[name='ColumnName']").attr("content", fd.itemName);
                $("head > meta[name='ColumnDescription']").attr("content", fd.desc);
                $("head > meta[name='ColumnKeywords']").attr("content", fd.keyword);
                $("head > meta[name='ColumnType']").attr("content", fd.type);
            }
        });
    });

    app.controller('tanchuangCtrl', function ($scope, global, $rootScope) {
        $rootScope.showSVG = false;
        //获取网站皮肤
        $rootScope.image_path = "images";
        if (global.isRequestSkinJson) {
            $.ajax({
                url: '/cn/css/common/data_.json',
                type: 'get',
                dataType: 'json',
                success: function (data) {
                    if (data.data == 'grayscale') {
                        $("body").addClass("grayscale");
                        $rootScope.image_path = "images_gray";
                        $rootScope.isGray = true;
                        $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                        var ieret = global.getIEVersion();

                        if (ieret != -1) {
                            if (ieret >= 10 || ieret == 'edge') {
                                $rootScope.showSVG = true;
                            } else {
                                $rootScope.showSVG = false;
                            }
                        }
                    }else if (data.data == 'grayscaleIndex') {
                         
                        //  sessionStorage.getItem("currentUrl") != location.href
                        console.log(sessionStorage.getItem("currentUrl"));
                        //  thisurl=window.location.host+window.location.pathname;
                        isindexurl = (sessionStorage.getItem("currentUrl").split(window.location.host))[1];
                        if (isindexurl == "/cn/view/pages/index/index.html" ||isindexurl == "/cn/view/pages/index/tanchuang.html") {
                            $("body").addClass("grayscale");
                            $rootScope.image_path = "images_gray";
                            $rootScope.isGray = true;
                            $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                            var ieret = global.getIEVersion();

                            if (ieret != -1) {
                                if (ieret >= 10 || ieret == 'edge') {
                                    $rootScope.showSVG = true;
                                    // grayscale($('#Qr1'));
                                    // grayscale($('#wenzhang-content'));
                                    console.log(0)
                                } else {
                                    $rootScope.showSVG = false;
                                }
                            }
                        } else {
                            $rootScope.showSVG = false;
                        }
                        //  console.log(window.location.host+window.location.pathname);
                    }  else {
                        $rootScope.image_path = "images";
                        $rootScope.isGray = false;
                        $rootScope.svgGrayscaleFilter = "";
                    }
                },
                error: function () {
                    global.getCDN({ url: '/Skin/getCurkind' }, function (res) {
                        if (res.rptCode == 200) {
                            if (res.data == 'grayscale') {
                                $("body").addClass("grayscale");
                                $rootScope.image_path = "images_gray";
                                $rootScope.isGray = true;
                                $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                                var ieret = global.getIEVersion();

                                if (ieret != -1) {
                                    if (ieret >= 10 || ieret == 'edge') {
                                        $rootScope.showSVG = true;
                                    } else {
                                        $rootScope.showSVG = false;
                                    }
                                }
                            }else if (res.data == 'grayscaleIndex') {
                                 
                                //  sessionStorage.getItem("currentUrl") != location.href
                                console.log(sessionStorage.getItem("currentUrl"));
                                //  thisurl=window.location.host+window.location.pathname;
                                isindexurl = (sessionStorage.getItem("currentUrl").split(window.location.host))[1];
                                if (isindexurl == "/cn/view/pages/index/index.html" ||isindexurl == "/cn/view/pages/index/tanchuang.html") {
                                    $("body").addClass("grayscale");
                                    $rootScope.image_path = "images_gray";
                                    $rootScope.isGray = true;
                                    $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                                    var ieret = global.getIEVersion();
        
                                    if (ieret != -1) {
                                        if (ieret >= 10 || ieret == 'edge') {
                                            $rootScope.showSVG = true;
                                            // grayscale($('#Qr1'));
                                    // grayscale($('#wenzhang-content'));
                                    
                                            console.log(0)
                                        } else {
                                            $rootScope.showSVG = false;
                                        }
                                    }
                                } else {
                                    $rootScope.showSVG = false;
                                }
                            } else {
                                $rootScope.image_path = "images";
                                $rootScope.isGray = false;
                                $rootScope.svgGrayscaleFilter = "";
                            }
                        } else {
                            $rootScope.image_path = "images";
                            $rootScope.isGray = false;
                            $rootScope.svgGrayscaleFilter = "";
                        }
                    })
                }
            })
        } else {
            global.getCDN({ url: '/Skin/getCurkind' }, function (res) {
                if (res.rptCode == 200) {
                    if (res.data == 'grayscale') {
                        $("body").addClass("grayscale");
                        $rootScope.image_path = "images_gray";
                        $rootScope.isGray = true;
                        $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                        var ieret = global.getIEVersion();

                        if (ieret != -1) {
                            if (ieret >= 10 || ieret == 'edge') {
                                $rootScope.showSVG = true;
                            } else {
                                $rootScope.showSVG = false;
                            }
                        }
                    }else if (res.data == 'grayscaleIndex') {
                         
                        //  sessionStorage.getItem("currentUrl") != location.href
                        console.log(sessionStorage.getItem("currentUrl"));
                        //  thisurl=window.location.host+window.location.pathname;
                        isindexurl = (sessionStorage.getItem("currentUrl").split(window.location.host))[1];
                        if (isindexurl == "/cn/view/pages/index/index.html" ||isindexurl == "/cn/view/pages/index/tanchuang.html") {
                            $("body").addClass("grayscale");
                            $rootScope.image_path = "images_gray";
                            $rootScope.isGray = true;
                            $rootScope.svgGrayscaleFilter = "url('#grayscale')";
                            var ieret = global.getIEVersion();

                            if (ieret != -1) {
                                if (ieret >= 10 || ieret == 'edge') {
                                    $rootScope.showSVG = true;
                                    // grayscale($('#Qr1'));
                                    // grayscale($('#wenzhang-content'));
                                    console.log(0)
                                } else {
                                    $rootScope.showSVG = false;
                                }
                            }
                        } else {
                            $rootScope.showSVG = false;
                        }
                        //  console.log(window.location.host+window.location.pathname);
                    } else {
                        $rootScope.image_path = "images";
                        $rootScope.isGray = false;
                        $rootScope.svgGrayscaleFilter = "";
                    }
                } else {
                    $rootScope.image_path = "images";
                    $rootScope.isGray = false;
                    $rootScope.svgGrayscaleFilter = "";
                }
            })
        }
        global.getCDN({ url: '/advertisementsShow/getAdvShowList' }, function (data) {
            if (data.rptCode == 200) {
                var rows = data.data;
                for (var i = 0; i < rows.length; i++) {
                    if (rows[i].advLocation == "P1") {
                        $scope.index_tanchuang = rows[i];
                    }
                }
            } else {
                console.log(data);
            }
        }, function (data) {
            console.log(data);
        });
    });

    app.controller('guozhaiCtrl', function ($scope, global) {
        $scope.index_guozhai_url = "ht" + "tps://yield.chinabond.com.cn/cbweb-cbrc-web/cbrc/showCbrc";
    });
})(app);


